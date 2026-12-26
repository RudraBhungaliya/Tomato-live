import { type CSSProperties, useEffect, useId, useRef } from "react";

type Star = { x: number; y: number; depth: number; size: number; phase: number; warm: boolean };
type Comet = { x: number; y: number; speed: number; life: number };

const FRAME = 1000 / 30;

/** The sky behind everything. `calm` holds it still under the maps, which move enough already. */
export function Cosmos({ calm }: { calm: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const el = canvas.current!;
    const pen = el.getContext("2d");
    if (!pen) return;
    const still = calm || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let stars: Star[] = [];
    let comet: Comet | null = null;
    let nextComet = 2500;
    let width = 0;
    let height = 0;
    let frame = 0;
    let last = 0;
    const lean = { x: 0, y: 0, toX: 0, toY: 0 };

    const draw = (now: number) => {
      pen.clearRect(0, 0, width, height);
      lean.x += (lean.toX - lean.x) * 0.05;
      lean.y += (lean.toY - lean.y) * 0.05;
      for (const s of stars) {
        const twinkle = still ? 0.75 : 0.6 + 0.4 * Math.sin(now / 900 + s.phase);
        const drift = still ? 0 : (now / 1000) * s.depth * 2;
        pen.globalAlpha = twinkle * (0.25 + s.depth * 0.7);
        pen.fillStyle = s.warm ? "#ffd2a8" : "#dfe3ff";
        pen.beginPath();
        pen.arc(
          (s.x + drift + lean.x * s.depth * 18) % width,
          s.y + lean.y * s.depth * 18,
          s.size,
          0,
          Math.PI * 2,
        );
        pen.fill();
      }
      if (still) return;
      if (!comet && now > nextComet) {
        comet = { x: Math.random() * width * 0.6, y: Math.random() * height * 0.35, speed: 9 + Math.random() * 6, life: 1 };
        nextComet = now + 7000 + Math.random() * 9000;
      }
      if (comet) {
        comet.x += comet.speed;
        comet.y += comet.speed * 0.42;
        comet.life -= 0.018;
        const tail = pen.createLinearGradient(comet.x, comet.y, comet.x - 130, comet.y - 55);
        tail.addColorStop(0, "#ffe3c4");
        tail.addColorStop(1, "transparent");
        pen.globalAlpha = Math.max(0, comet.life);
        pen.strokeStyle = tail;
        pen.lineWidth = 1.6;
        pen.beginPath();
        pen.moveTo(comet.x, comet.y);
        pen.lineTo(comet.x - 130, comet.y - 55);
        pen.stroke();
        if (comet.life <= 0) comet = null;
      }
    };

    const resize = () => {
      const scale = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      el.width = width * scale;
      el.height = height * scale;
      pen.setTransform(scale, 0, 0, scale, 0, 0);
      stars = Array.from({ length: Math.min(260, Math.round((width * height) / 5200)) }, () => {
        const depth = Math.random() ** 2;
        return {
          x: Math.random() * width,
          y: Math.random() * height,
          depth,
          size: 0.4 + depth * 1.2,
          phase: Math.random() * Math.PI * 2,
          warm: Math.random() < 0.25,
        };
      });
      draw(performance.now());
    };
    const loop = (now: number) => {
      frame = requestAnimationFrame(loop);
      if (now - last < FRAME) return;
      last = now;
      draw(now);
    };
    const follow = (e: PointerEvent) => {
      lean.toX = e.clientX / width - 0.5;
      lean.toY = e.clientY / height - 0.5;
    };

    resize();
    window.addEventListener("resize", resize);
    if (!still) {
      nextComet = performance.now() + 2500;
      window.addEventListener("pointermove", follow);
      frame = requestAnimationFrame(loop); // the browser pauses this in hidden tabs
    }
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", follow);
    };
  }, [calm]);

  return (
    <div aria-hidden className="nebula pointer-events-none fixed inset-0 -z-10">
      <canvas ref={canvas} className="size-full" />
    </div>
  );
}

const ORBIT = "M -178 0 A 178 46 0 1 0 178 0 A 178 46 0 1 0 -178 0";

function Orbit() {
  return (
    <>
      <path d={ORBIT} fill="none" stroke="#ffb347" strokeOpacity=".35" strokeWidth="9" />
      <path d={ORBIT} fill="none" stroke="#ffe3c4" strokeOpacity=".7" strokeWidth="1.2" />
      {[0, 1, 2].map((n) => (
        <g key={n} className="orbiter" style={{ offsetPath: `path("${ORBIT}")`, animationDelay: `${n * -4}s` }}>
          <circle r="11" fill="#ffd9a0" opacity=".25" />
          <circle r="5" fill="#fff4e2" />
        </g>
      ))}
    </>
  );
}

/** The tomato, as a planet with riders in orbit. */
export function TomatoPlanet({ className = "" }: { className?: string }) {
  const id = useId();
  const tilt = "rotate(-18)";
  return (
    <svg viewBox="-200 -170 400 340" aria-hidden className={`planet-float overflow-visible ${className}`}>
      <defs>
        <radialGradient id={`${id}body`} cx=".34" cy=".28" r=".85">
          <stop offset="0" stopColor="#ffb199" />
          <stop offset=".3" stopColor="#ff5c4d" />
          <stop offset=".72" stopColor="#c4203a" />
          <stop offset="1" stopColor="#4a0a2c" />
        </radialGradient>
        <radialGradient id={`${id}glow`}>
          <stop offset=".5" stopColor="#ff5c4d" stopOpacity=".5" />
          <stop offset="1" stopColor="#ff5c4d" stopOpacity="0" />
        </radialGradient>
        {/* Only the near half of the orbit passes in front of the planet. */}
        <clipPath id={`${id}front`}>
          <rect x="-200" y="0" width="400" height="80" />
        </clipPath>
      </defs>
      <circle r="165" fill={`url(#${id}glow)`} />
      <g transform={tilt}>
        <Orbit />
      </g>
      <circle r="104" fill={`url(#${id}body)`} />
      <g fill="none" stroke="#fff" strokeOpacity=".1" strokeWidth="7" strokeLinecap="round">
        <path d="M-84 -34Q-10 -6 78 -52" />
        <path d="M-94 14Q0 48 97 4" />
        <path d="M-68 62Q8 88 74 52" />
      </g>
      <ellipse cx="-40" cy="-52" rx="24" ry="13" fill="#fff" opacity=".35" transform="rotate(-32 -40 -52)" />
      <g transform="translate(6 -98)">
        <path
          d="M0 4C-14 -10 -40 -8 -50 8C-32 12 -20 16 -10 12C-14 22 -12 32 -4 40C0 28 6 20 10 12C24 18 38 14 50 2C34 -8 14 -8 0 4Z"
          fill="#2fd191"
        />
        <path d="M0 4C-14 -10 -40 -8 -50 8C-30 4 -14 4 0 4Z" fill="#8df0c4" opacity=".6" />
        <path d="M0 6C-2 -8 4 -18 14 -24" fill="none" stroke="#1c9c6b" strokeWidth="7" strokeLinecap="round" />
      </g>
      <g transform={tilt} clipPath={`url(#${id}front)`}>
        <Orbit />
      </g>
    </svg>
  );
}

const WORLDS = [
  ["#ffd9a0", "#ff8a3d", "#6b1d2e"],
  ["#c9f7e1", "#22b48a", "#0b3350"],
  ["#ffd0d8", "#f0486b", "#3d0f4a"],
  ["#d6e4ff", "#5b8cff", "#1c1a5e"],
  ["#fff0b8", "#e8b021", "#5a2a12"],
  ["#d9f4ff", "#2fa9c9", "#122a5c"],
] as const;

/** Every kitchen is its own small world. `index` picks the colours. */
export function World({ index, className = "" }: { index: number; className?: string }) {
  const id = useId();
  const [light, main, dark] = WORLDS[index % WORLDS.length]!;
  const ringed = index % 2 === 1;
  return (
    <svg viewBox="-60 -60 120 120" aria-hidden className={`overflow-visible ${className}`}>
      <defs>
        <radialGradient id={id} cx=".32" cy=".28" r=".85">
          <stop offset="0" stopColor={light} />
          <stop offset=".4" stopColor={main} />
          <stop offset="1" stopColor={dark} />
        </radialGradient>
        <clipPath id={`${id}c`}>
          <circle r="38" />
        </clipPath>
      </defs>
      <circle r="50" fill={main} opacity=".14" />
      <circle r="38" fill={`url(#${id})`} />
      <g clipPath={`url(#${id}c)`} fill={light} opacity=".2" transform={`rotate(${index * 37 - 20})`}>
        <rect x="-45" y="-18" width="90" height="6" rx="3" />
        <rect x="-45" y="2" width="90" height="10" rx="5" />
        <rect x="-45" y="22" width="90" height="4" rx="2" />
      </g>
      {ringed && (
        <path d="M-37 -7C-66 4 -62 18 -14 13C34 8 70 -10 50 -19C46 -21 42 -20 36 -19" fill="none" stroke={light} strokeOpacity=".8" strokeWidth="3" strokeLinecap="round" />
      )}
    </svg>
  );
}

const SPARKS = Array.from({ length: 48 }, (_, i) => {
  const angle = (i / 48) * Math.PI * 2;
  const reach = 90 + ((i * 53) % 170);
  return {
    "--x": `${Math.cos(angle) * reach * 1.5}px`,
    "--y": `${Math.sin(angle) * reach}px`,
    "--c": ["#ff5c4d", "#ffb347", "#2fd191", "#fff4e2"][i % 4],
    animationDelay: `${(i % 6) * 40}ms`,
  } as CSSProperties;
});

/** A small supernova for a delivered order. */
export function Supernova() {
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 z-20 grid place-items-center overflow-hidden">
      {SPARKS.map((style, i) => (
        <i key={i} className="spark" style={style} />
      ))}
    </div>
  );
}
