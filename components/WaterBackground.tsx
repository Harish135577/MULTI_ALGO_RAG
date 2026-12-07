'use client';

import React, { useEffect, useRef } from 'react';

interface Ripple {
  x: number;
  y: number;
  radius: number;
  maxRadius: number;
  alpha: number;
  speed: number;
  lineWidth: number;
}

export default function WaterBackground() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    let animationFrameId = 0;
    let width = (canvas.width = window.innerWidth);
    let height = (canvas.height = window.innerHeight);

    const ripples: Ripple[] = [];
    let lastMouseX = -999;
    let lastMouseY = -999;
    let time = 0;

    const handleResize = () => {
      width = canvas.width = window.innerWidth;
      height = canvas.height = window.innerHeight;
    };

    const spawnRipple = (x: number, y: number, isClick = false) => {
      if (ripples.length > 45) ripples.shift();
      ripples.push({
        x,
        y,
        radius: isClick ? 6 : 2,
        maxRadius: isClick ? 190 : 115,
        alpha: isClick ? 0.55 : 0.34,
        speed: isClick ? 2.6 : 1.75,
        lineWidth: isClick ? 2.6 : 1.6,
      });
    };

    const handleMouseMove = (e: MouseEvent) => {
      const dx = e.clientX - lastMouseX;
      const dy = e.clientY - lastMouseY;
      // Spawn a new ripple every ~26px of cursor movement for smooth water trail
      if (dx * dx + dy * dy > 676) {
        spawnRipple(e.clientX, e.clientY, false);
        lastMouseX = e.clientX;
        lastMouseY = e.clientY;
      }
    };

    const handleMouseDown = (e: MouseEvent) => {
      spawnRipple(e.clientX, e.clientY, true);
    };

    window.addEventListener('resize', handleResize);
    window.addEventListener('mousemove', handleMouseMove, { passive: true });
    window.addEventListener('mousedown', handleMouseDown, { passive: true });

    const drawAmbientCaustics = (t: number) => {
      // Soft sunlit water shimmer blobs drifting gently across the #a7cafa base
      const blobs = [
        {
          x: width * (0.25 + 0.08 * Math.sin(t * 0.008)),
          y: height * (0.25 + 0.06 * Math.cos(t * 0.007)),
          r: Math.max(width, height) * 0.38,
          color: 'rgba(255, 255, 255, 0.32)',
        },
        {
          x: width * (0.78 + 0.07 * Math.cos(t * 0.006)),
          y: height * (0.68 + 0.07 * Math.sin(t * 0.009)),
          r: Math.max(width, height) * 0.42,
          color: 'rgba(219, 238, 255, 0.28)',
        },
        {
          x: width * (0.52 + 0.06 * Math.sin(t * 0.005 + 1.5)),
          y: height * (0.48 + 0.05 * Math.cos(t * 0.006 + 1.2)),
          r: Math.max(width, height) * 0.34,
          color: 'rgba(92, 158, 245, 0.16)',
        },
      ];

      for (const b of blobs) {
        const grad = ctx.createRadialGradient(b.x, b.y, 0, b.x, b.y, b.r);
        grad.addColorStop(0, b.color);
        grad.addColorStop(1, 'rgba(167, 202, 250, 0)');
        ctx.fillStyle = grad;
        ctx.fillRect(0, 0, width, height);
      }
    };

    const render = () => {
      time += 1;

      // 1. Base Crystal Water Gradient anchored on #a7cafa
      const bgGrad = ctx.createLinearGradient(0, 0, 0, height);
      bgGrad.addColorStop(0, '#e8f3ff');
      bgGrad.addColorStop(0.5, '#a7cafa');
      bgGrad.addColorStop(1, '#7eb2f7');
      ctx.fillStyle = bgGrad;
      ctx.fillRect(0, 0, width, height);

      // 2. Ambient slow caustic light waves
      drawAmbientCaustics(time);

      // 3. Cursor-driven water reflex ripples
      for (let i = ripples.length - 1; i >= 0; i--) {
        const r = ripples[i];
        r.radius += r.speed;
        const progress = r.radius / r.maxRadius;
        const currentAlpha = r.alpha * (1 - progress);

        if (progress >= 1 || currentAlpha <= 0.005) {
          ripples.splice(i, 1);
          continue;
        }

        // Outer bright specular highlight ring
        ctx.beginPath();
        ctx.arc(r.x, r.y, r.radius, 0, Math.PI * 2);
        ctx.strokeStyle = `rgba(255, 255, 255, ${currentAlpha.toFixed(3)})`;
        ctx.lineWidth = r.lineWidth * (1 - progress * 0.5);
        ctx.stroke();

        // Inner subtle deep-water refraction shadow ring
        if (r.radius > 8) {
          ctx.beginPath();
          ctx.arc(r.x, r.y, r.radius - 4, 0, Math.PI * 2);
          ctx.strokeStyle = `rgba(24, 90, 195, ${(currentAlpha * 0.38).toFixed(3)})`;
          ctx.lineWidth = Math.max(0.8, r.lineWidth * 0.6);
          ctx.stroke();
        }
      }

      animationFrameId = window.requestAnimationFrame(render);
    };

    render();

    return () => {
      window.cancelAnimationFrame(animationFrameId);
      window.removeEventListener('resize', handleResize);
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('mousedown', handleMouseDown);
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className="fixed inset-0 z-0 h-full w-full pointer-events-none"
    />
  );
}