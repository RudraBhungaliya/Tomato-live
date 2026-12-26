import type { CSSProperties, ReactNode } from "react";

const LANE = "M 1230 418 C 1090 404 1010 380 900 388 S 560 440 -60 424";

function Cypress({ x, y, size = 1 }: { x: number; y: number; size?: number }) {
  return (
    <g transform={`translate(${x} ${y}) scale(${size})`}>
      <path d="M-2 0h4v-10h-4z" fill="#5d4632" />
      <path d="M0 -92C11 -66 13 -30 8 -8Q0 -2 -8 -8C-13 -30 -11 -66 0 -92Z" fill="#3f5733" />
      <path d="M0 -92C11 -66 13 -30 8 -8Q4 -4 1 -5C5 -34 5 -64 0 -92Z" fill="#334829" />
    </g>
  );
}

function OliveTree({ x, y, size = 1 }: { x: number; y: number; size?: number }) {
  return (
    <g transform={`translate(${x} ${y}) scale(${size})`}>
      <path d="M-4 0C-2 -14 -8 -20 -12 -30M1 0C1 -16 8 -20 12 -32" fill="none" stroke="#6b513a" strokeWidth="5" strokeLinecap="round" />
      <circle cx="-14" cy="-40" r="18" fill="#70864a" />
      <circle cx="14" cy="-42" r="20" fill="#667c42" />
      <circle cx="0" cy="-54" r="20" fill="#7f9556" />
    </g>
  );
}

function Farmhouse() {
  const awning = [0, 1, 2, 3, 4, 5, 6, 7];
  return (
    <g transform="translate(850 212)">
      {/* chimney */}
      <path d="M150 8h20v44h-20z" fill="#a08a6e" />
      <path d="M146 4h28v8h-28z" fill="#8a755b" />
      <g fill="none" stroke="#fffaf0" strokeWidth="9" strokeLinecap="round">
        <path className="smoke" d="M160 -4c-8 -14 10 -18 2 -34" />
        <path className="smoke" style={{ animationDelay: "-2.5s" }} d="M160 -4c-8 -14 10 -18 2 -34" />
      </g>
      {/* stone wing */}
      <path d="M176 84h84v76h-84z" fill="#d9c6a4" />
      <path d="M168 88l16 -34h70l18 34z" fill="#96452f" />
      <g fill="#c7b18b">
        <path d="M184 100h16v7h-16zM232 96h18v7h-18zM186 140h14v7h-14zM236 144h16v7h-16z" />
      </g>
      <path d="M206 108h26v28h-26z" fill="#fff6e0" />
      <path d="M209 111h20v22h-20z" fill="#f0bd5a" />
      <path d="M219 111v22M209 122h20" stroke="#fff6e0" strokeWidth="2.5" />
      {/* main house */}
      <path d="M0 62h180v98H0z" fill="#f8edd6" />
      <path d="M140 62h40v98h-40z" fill="#ecdcbb" />
      <path d="M-14 66L24 14h132l38 52z" fill="#b4523a" />
      <path d="M-14 66L24 14h20L10 66z" fill="#c4634a" />
      <path d="M2 50h176M12 36h156M20 24h142" stroke="#98422d" strokeWidth="1.6" opacity=".55" />
      <path d="M52 40l18 -18 18 18v14H52z" fill="#f8edd6" />
      <path d="M46 42l24 -24 24 24" fill="none" stroke="#98422d" strokeWidth="5" strokeLinejoin="round" />
      <path d="M63 36h14v14H63z" fill="#f0bd5a" />
      {/* awning, windows and door */}
      <path d="M16 104h36v34H16zM128 104h36v34h-36z" fill="#fff9ea" />
      <path d="M20 108h28v26H20zM132 108h28v26h-28z" fill="#f0bd5a" />
      <path d="M34 108v26M146 108v26" stroke="#fff9ea" strokeWidth="3" />
      <path d="M10 138h48v7H10zM122 138h48v7h-48z" fill="#7a5a3d" />
      <g fill="#c94f36">
        {[16, 26, 36, 46, 128, 138, 148, 158].map((x) => (
          <circle key={x} cx={x + 2} cy="136" r="4.5" />
        ))}
      </g>
      <path d="M72 160v-42a18 18 0 0 1 36 0v42z" fill="#3f5733" />
      <path d="M90 100v60" stroke="#334829" strokeWidth="2" />
      <circle cx="85" cy="134" r="2" fill="#d9a441" />
      {awning.map((n) => (
        <path key={n} d={`M${10 + n * 20} 78h20v14a10 9 0 0 1 -20 0z`} fill={n % 2 ? "#fffaf0" : "#b93d26"} />
      ))}
      {/* tables outside */}
      <g stroke="#6b513a" strokeWidth="3" strokeLinecap="round">
        <path d="M-52 146h34M-35 146v18M-43 164h16" />
      </g>
      <path d="M-70 122q35 -30 70 0z" fill="#fffaf0" />
      <path d="M-47 112q12 -8 24 0l3 10h-30z" fill="#b93d26" />
      <path d="M-35 106v40" stroke="#6b513a" strokeWidth="2.5" />
    </g>
  );
}

function Rider() {
  return (
    <g className="lane-rider" style={{ offsetPath: `path("${LANE}")` }}>
      <g transform="translate(0 -13)" strokeLinecap="round" strokeLinejoin="round" fill="none">
        <circle cx="-15" r="11" stroke="#2f2a22" strokeWidth="2.4" />
        <circle cx="15" r="11" stroke="#2f2a22" strokeWidth="2.4" />
        <path d="M-15 0L-7 -15L9 -14L0 0ZM15 0L0 0M9 -14L12 -20M-7 -15L-11 -22" stroke="#b93d26" strokeWidth="2.6" />
        <path d="M9 -20L2 -14L-1 -2" stroke="#33475a" strokeWidth="5" />
        <path d="M8 -22L4 -40" stroke="#fff9ea" strokeWidth="9" />
        <path d="M4 -37L-9 -24" stroke="#fff9ea" strokeWidth="4" />
        <circle cx="1" cy="-51" r="6.5" fill="#c98f66" />
        <path d="M-8 -53a9 8 0 0 1 17 -1z" fill="#d9a441" />
        <path d="M14 -40h20v18H14z" fill="#b93d26" stroke="#8f2d1b" strokeWidth="1.5" />
      </g>
    </g>
  );
}

/** Late afternoon at the restaurant: hills, the farmhouse and a rider leaving with dinner. */
export function Landscape({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 1200 460" preserveAspectRatio="xMaxYMax slice" aria-hidden className={className}>
      <circle cx="886" cy="140" r="84" fill="#f6cf86" opacity=".35" />
      <circle cx="886" cy="140" r="46" fill="#f4bf66" />
      <g fill="none" stroke="#6f6656" strokeWidth="2.4" strokeLinecap="round">
        <path d="M1050 96q8 -9 14 0q6 -9 14 0M1092 74q6 -7 11 0q5 -7 11 0" />
      </g>
      <path d="M0 330C150 292 270 306 420 276S700 214 860 246S1090 206 1200 226V460H0Z" fill="#d5d7b3" />
      <path d="M0 356C200 326 330 346 520 312S860 262 1200 292V460H0Z" fill="#b6c08d" />
      <g fill="none" stroke="#a1ad76" strokeWidth="3">
        <path d="M480 322C560 322 640 336 700 372M540 311C620 312 700 326 760 366M600 300C690 302 760 320 816 360M664 290C740 292 800 306 850 340" />
      </g>
      <Cypress x={596} y={324} size={0.6} />
      <Cypress x={622} y={322} size={0.75} />
      <Cypress x={648} y={320} size={0.55} />
      <path d="M0 392C240 364 420 392 640 366S980 336 1200 356V460H0Z" fill="#8fa362" />
      <OliveTree x={712} y={372} size={0.9} />
      <Cypress x={816} y={372} size={1.25} />
      <Farmhouse />
      <Cypress x={1136} y={376} size={1.4} />
      <Cypress x={1172} y={380} size={1.1} />
      <path d={LANE} fill="none" stroke="#ead9b4" strokeWidth="22" />
      <path d="M940 372C944 380 936 386 926 392" fill="none" stroke="#ead9b4" strokeWidth="16" />
      <Rider />
      <path d="M0 440C260 420 420 446 700 436S1040 424 1200 436V460H0Z" fill="#64794a" />
      <g stroke="#fffaf0" strokeWidth="4" strokeLinecap="round">
        <path d="M1010 418v28M1050 418v28M1090 419v28M1130 420v28M1170 421v28M1000 426h200M1000 437h200" />
      </g>
    </svg>
  );
}

const COTTAGES = [
  ["#b4523a", "#f8edd6", "#b93d26", "#e9e4c6"],
  ["#4c6470", "#f3ead8", "#4c6470", "#dde5dd"],
  ["#c08a2f", "#fbf1da", "#8a5a1c", "#f2e4bf"],
  ["#4f6b3c", "#f4e8cf", "#4f6b3c", "#e0e6c8"],
  ["#8a4a56", "#f8e9dc", "#8a4a56", "#efdcd4"],
] as const;

/** Every kitchen has its own house. `index` picks the colours. */
export function Cottage({ index, className = "" }: { index: number; className?: string }) {
  const [roof, wall, stripe, sky] = COTTAGES[Math.max(0, index) % COTTAGES.length]!;
  return (
    <svg viewBox="0 0 96 96" aria-hidden className={`rounded-xl ${className}`}>
      <path d="M0 0h96v96H0z" fill={sky} />
      <path d="M0 70C24 60 60 66 96 58V96H0Z" fill="#a9b67c" />
      <path d="M0 82C30 74 64 82 96 76V96H0Z" fill="#879b5b" />
      {index % 2 === 0 ? (
        <path d="M80 80C72 64 74 40 80 28C86 40 88 64 80 80Z" fill="#4a6238" />
      ) : (
        <g fill="#6d8447">
          <circle cx="80" cy="54" r="11" />
          <circle cx="74" cy="60" r="8" />
          <path d="M79 60h3v20h-3z" fill="#6b513a" />
        </g>
      )}
      <path d="M58 20h7v14h-7z" fill="#a08a6e" />
      <path d="M18 44h50v38H18z" fill={wall} />
      <path d="M11 46L24 26h38l13 20z" fill={roof} />
      {[0, 1, 2, 3, 4].map((n) => (
        <path key={n} d={`M${18 + n * 10} 50h10v6a5 4.5 0 0 1 -10 0z`} fill={n % 2 ? "#fffaf0" : stripe} />
      ))}
      <path d="M38 82V70a5.5 5.5 0 0 1 11 0v12z" fill="#5d4632" />
      <path d="M23 65h10v9H23zM54 65h10v9H54z" fill="#f0bd5a" />
    </svg>
  );
}

/** A dish served on a stoneware plate with a coloured rim. */
export function Plate({ glaze, children }: { glaze: string; children: ReactNode }) {
  return (
    <span className="plate grid size-16 shrink-0 place-items-center rounded-full" style={{ "--glaze": glaze } as CSSProperties}>
      {children}
    </span>
  );
}

const LEAVES = Array.from({ length: 30 }, (_, i) => ({
  left: `${(i * 37) % 100}%`,
  "--sway": `${((i * 29) % 120) - 60}px`,
  "--turn": `${200 + ((i * 71) % 400)}deg`,
  background: ["#b93d26", "#5d7a3f", "#d9a441", "#8fa362"][i % 4],
  animationDelay: `${(i % 10) * 110}ms`,
})) as CSSProperties[];

/** Leaves drift down when an order arrives. */
export function Leaves() {
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 z-20 overflow-hidden">
      {LEAVES.map((style, i) => (
        <i key={i} className="leaf" style={style} />
      ))}
    </div>
  );
}
