import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
FILES = (
    "docker-compose.yml", "backend/Dockerfile", "backend/requirements.txt",
    "Dockerfile.frontend", "docker/frontend-env.mjs", ".dockerignore", ".env.example", "DOCKER.md",
)
KEYS = {"GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY"}


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_packaging_files_and_context():
    for name in FILES:
        assert (ROOT / name).is_file(), name
    patterns = read(".dockerignore").splitlines()
    for pattern in (
        ".git", ".env", ".env.*", "**/.env", "**/.env.*", "node_modules", ".next",
        "backend/venv", "**/__pycache__", "**/.pytest_cache", "**/*.pyc",
    ):
        assert pattern in patterns
    assert patterns.index("!.env.example") > patterns.index("**/.env.*")
    services = yaml.safe_load(read("docker-compose.yml"))["services"]
    for service, dockerfile in (("backend", "backend/Dockerfile"), ("frontend", "Dockerfile.frontend")):
        build = services[service]["build"]
        assert build["context"] == "." and build["dockerfile"] == dockerfile
        assert not re.search(r"^(COPY|ADD)\s+(?:\./?|\.env\S*)\s", read(dockerfile), re.M)


def test_database_and_api_health():
    config = yaml.safe_load(read("docker-compose.yml"))
    services = config["services"]
    db = services["postgres"]
    assert db["image"] == "pgvector/pgvector:pg17"
    assert "pgdata:/var/lib/postgresql/data" in db["volumes"]
    assert "./backend/init_local_db.sql:/docker-entrypoint-initdb.d/01_init.sql:ro" in db["volumes"]
    assert "pg_isready" in db["healthcheck"]["test"][1]
    assert not db.get("ports")
    api = services["backend"]
    assert api["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert "@postgres:5432/" in api["environment"]["DATABASE_URL"]
    assert api["environment"]["USE_PASE_ORCHESTRATOR"] == "${USE_PASE_ORCHESTRATOR:-true}"
    assert "hf_cache:/home/api/huggingface_cache" in api["volumes"]
    assert services["frontend"]["depends_on"]["backend"]["condition"] == "service_healthy"
    assert {"hf_cache", "pgdata", "ollama_data"} <= config["volumes"].keys()


def test_native_and_container_ollama():
    services = yaml.safe_load(read("docker-compose.yml"))["services"]
    api = services["backend"]
    assert api["environment"]["OLLAMA_BASE_URL"] == "${OLLAMA_BASE_URL:-http://host.docker.internal:11434}"
    assert api["environment"]["OLLAMA_MAX_CONCURRENCY"] == "${OLLAMA_MAX_CONCURRENCY:-1}"
    assert "host.docker.internal:host-gateway" in api["extra_hosts"]
    assert "ollama" not in api["depends_on"]
    ollama = services["ollama"]
    assert ollama["profiles"] == ["local-llm"]
    assert ollama["image"] == "ollama/ollama:latest"
    assert "ollama_data:/root/.ollama" in ollama["volumes"]
    assert ollama["network_mode"] == "service:backend"
    assert ollama["environment"]["OLLAMA_HOST"] == "127.0.0.1:11434"
    assert "http://ollama:11434" in api["command"][-1]
    assert "http://127.0.0.1:11434" in api["command"][-1]


def test_non_root_runners_and_public_api_address():
    backend = read("backend/Dockerfile")
    assert "USER api" in backend and "HEALTHCHECK" in backend and "/api/health" in backend
    assert "HF_HOME=/home/api/huggingface_cache" in backend
    assert '["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]' in backend
    frontend = read("Dockerfile.frontend")
    assert "USER nextjs" in frontend and ".next/standalone" in frontend
    assert "NEXT_STANDALONE=1" in frontend and "server.js" in frontend
    service = yaml.safe_load(read("docker-compose.yml"))["services"]["frontend"]
    assert service["build"]["args"] == service["environment"] == {
        "NEXT_PUBLIC_API_URL": "${NEXT_PUBLIC_API_URL:-http://localhost:8000}"
    }


def test_credentials_are_runtime_only():
    example = dict(line.split("=", 1) for line in read(".env.example").splitlines() if line and not line.startswith("#"))
    services = yaml.safe_load(read("docker-compose.yml"))["services"]
    env = services["backend"]["environment"]
    for key in KEYS:
        assert example[key] == ""
        assert env[key] == "${" + key + ":-}"
    assert example["POSTGRES_PASSWORD"] == example["DATABASE_URL"] == ""
    password = services["postgres"]["environment"]["POSTGRES_PASSWORD"]
    assert password.startswith("${POSTGRES_PASSWORD:?") and password in env["DATABASE_URL"]
    for name in ("backend/Dockerfile", "Dockerfile.frontend"):
        assert not re.search(r"^(?:ARG|ENV)\s+.*(?:PASSWORD|API_KEY|TOKEN|SECRET)", read(name), re.M)
    for name in FILES:
        assert not re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:sk-|gsk_|AIza)[\w-]{20,}", read(name)), name
