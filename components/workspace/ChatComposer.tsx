import Link from "next/link";
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { ArrowUp, Mic, MicOff, Paperclip, Square } from "lucide-react";
import { Button, useToast } from "@/components/ui";
import type { Mode } from "./types";

interface Recognition {
  start(): void;
  abort(): void;
  onresult: (event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
  onerror: () => void;
  onend: () => void;
}

type SpeechWindow = Window & {
  SpeechRecognition?: new () => Recognition;
  webkitSpeechRecognition?: new () => Recognition;
};

interface ComposerProps {
  input: RefObject<HTMLTextAreaElement | null>;
  value: string;
  onChange: (text: string) => void;
  onSend: () => void;
  onCancel: () => void;
  sending: boolean;
  needsRack: boolean;
  mode: Mode;
}

export function ChatComposer({
  input, value, onChange, onSend, onCancel, sending, needsRack, mode,
}: ComposerProps) {
  const toast = useToast();
  const [listening, setListening] = useState(false);
  const speech = useRef<Recognition | null>(null);

  useLayoutEffect(() => {
    const area = input.current;
    if (!area) return;
    area.style.setProperty("height", "auto");
    area.style.setProperty("height", `${area.scrollHeight}px`);
  }, [input, value]);

  useEffect(() => () => {
    const active = speech.current;
    speech.current = null;
    active?.abort();
  }, []);

  function dictate() {
    if (speech.current) {
      const session = speech.current;
      speech.current = null;
      setListening(false);
      session.abort();
      return;
    }
    const browser = window as SpeechWindow;
    const Recognizer = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
    if (!Recognizer) {
      toast("Speech recognition is unavailable in this browser.", "info");
      return;
    }
    const session = new Recognizer();
    speech.current = session;
    session.onresult = (event) => {
      if (speech.current !== session) return;
      const transcript = event.results[0]?.[0]?.transcript;
      if (transcript) onChange([input.current?.value, transcript].filter(Boolean).join(" "));
      input.current?.focus();
    };
    session.onerror = () => {
      if (speech.current === session) toast("Dictation stopped. Check microphone access.", "error");
    };
    session.onend = () => {
      if (speech.current !== session) return;
      speech.current = null;
      setListening(false);
    };
    try {
      session.start();
      setListening(true);
    } catch {
      speech.current = null;
      toast("Could not start browser dictation.", "error");
    }
  }

  let placeholder = "Ask a question about your sources…";
  if (mode === "Global GAS²") placeholder = "Ask across your knowledge sources…";
  if (mode === "Scraping only" || mode === "Web racks") placeholder = "Ask about your indexed web pages…";
  if (needsRack) placeholder = "Choose a web rack to start…";

  return (
    <form onSubmit={(event) => {
      event.preventDefault();
      if (!needsRack && !listening && !sending && value.trim()) onSend();
    }} className="rounded-2xl border border-border-strong bg-surface p-3 shadow-sm focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/10">
      <textarea ref={input} rows={1} value={value} aria-label="Message" placeholder={placeholder}
        className="block max-h-[22dvh] min-h-11 w-full resize-none px-2 py-1 text-base leading-6 outline-none placeholder:text-muted"
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return;
          event.preventDefault();
          event.currentTarget.form?.requestSubmit();
        }} />
      <div className="flex items-center gap-1">
        <Link href="/" target="_blank" rel="noopener" title="Upload files in Knowledge sources (new tab)"
          aria-label="Upload files in Knowledge sources (new tab)"
          className="rounded-lg p-2.5 text-secondary hover:bg-surface-muted">
          <Paperclip size={18} />
        </Link>
        <Button size="icon" variant="ghost" aria-label={listening ? "Stop dictation" : "Start dictation"}
          title="Browser dictation may use an online speech service" aria-pressed={listening} onClick={dictate}>
          {listening ? <MicOff size={18} className="text-danger" /> : <Mic size={18} />}
        </Button>
        <span className="ml-auto mr-2 text-xs text-muted">
          {listening ? "Listening…" : <span className="hidden sm:inline">Shift + Enter for a new line</span>}
        </span>
        {sending ? (
          <Button key="stop" onClick={onCancel} variant="secondary" aria-label="Stop request">
            <Square size={14} fill="currentColor" />Stop
          </Button>
        ) : (
          <Button key="send" size="icon" type="submit" aria-label="Send message" disabled={listening || needsRack || !value.trim()}>
            <ArrowUp size={20} />
          </Button>
        )}
      </div>
    </form>
  );
}
