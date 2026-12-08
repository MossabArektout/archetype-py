// Everything shown is real. Sources:
// - HTTPie issue #925 (May 2020): https://github.com/httpie/cli/issues/925,
//   fixed by commit cd085cb, first released in 2.2.0.
// - Requests commit 2af05979 (PR #3598, Sept 2016), fixed by f002b730
//   "Move to_native_string to _internal_utils.py to avoid circular dependency".
// - Terminal output: archetype (branch fix/cycle-chain-display) run on those
//   exact tags and commits. Long chains are shown unwrapped.
// - Project counts: `archetype init . --infer` on each default branch,
//   2026-12-08.
// - CI: a real GitHub Actions run, added as a screenshot (CI_SHOT).
import { AbsoluteFill, Easing, Img, Sequence, interpolate, staticFile, useCurrentFrame } from "remotion";

const INK = "#0b0d12";
const PANEL = "#12151c";
const LINE = "#232733";
const FG = "#e8eaf0";
const DIM = "#8b91a1";
const BLUE = "#6d97ff";
const GREEN = "#3fb950";
const RED = "#ff6b6f";
const MONO = "'JetBrains Mono', Consolas, 'Courier New', monospace";
const SANS = "Inter, 'Segoe UI', Arial, sans-serif";

// Set to the screenshot file in public/ once the real CI run exists.
const CI_SHOT = null;

const fade = (frame, start, length = 12) =>
  interpolate(frame, [start, start + length], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

const Window = ({ title, width = 1500, children }) => (
  <div style={{ width, background: PANEL, borderRadius: 18, overflow: "hidden",
    boxShadow: "0 30px 80px rgba(0,0,0,.5)", border: `1px solid ${LINE}` }}>
    <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "16px 24px",
      borderBottom: `1px solid ${LINE}` }}>
      {["#ff5f57", "#febc2e", "#28c840"].map((c) => (
        <div key={c} style={{ width: 13, height: 13, borderRadius: 7, background: c }} />
      ))}
      <div style={{ marginLeft: 16, color: DIM, fontFamily: MONO, fontSize: 22 }}>{title}</div>
    </div>
    {children}
  </div>
);

// A scripted terminal: commands are typed, output lines appear one by one.
const Terminal = ({ title, steps, width, fontSize = 27, minHeight = 420 }) => {
  const frame = useCurrentFrame();
  const lines = [];
  for (const step of steps) {
    if (frame < step.at) break;
    if (step.cmd) {
      const typed = Math.floor((frame - step.at) * 1.5);
      lines.push({ text: step.cmd.slice(0, typed), cmd: true, typing: typed < step.cmd.length });
    } else {
      step.out.forEach((line, i) => {
        if (frame >= step.at + i * 2) lines.push(typeof line === "string" ? { text: line } : line);
      });
    }
  }
  return (
    <Window title={title} width={width}>
      <div style={{ padding: "22px 32px", minHeight, fontFamily: MONO, fontSize,
        lineHeight: 1.5, whiteSpace: "pre", color: FG }}>
        {lines.map((line, i) =>
          line.cmd ? (
            <div key={i}>
              <span style={{ color: BLUE }}>$ </span>
              {line.text}
              {line.typing || i === lines.length - 1 ? (
                <span style={{ opacity: Math.floor(frame / 15) % 2 ? 0 : 1 }}>▋</span>
              ) : null}
            </div>
          ) : (
            <div key={i} style={{ color: line.color || FG, fontWeight: line.bold ? 700 : 400 }}>
              {line.text || " "}
            </div>
          )
        )}
      </div>
    </Window>
  );
};

const Caption = ({ children, sub }) => {
  const frame = useCurrentFrame();
  return (
    <div style={{ position: "absolute", top: 56, width: "100%", textAlign: "center", fontFamily: SANS,
      opacity: fade(frame, 0), transform: `translateY(${(1 - fade(frame, 0)) * 12}px)` }}>
      <div style={{ fontSize: 48, fontWeight: 700, color: FG, letterSpacing: "-0.02em" }}>{children}</div>
      {sub ? <div style={{ fontSize: 28, color: DIM, marginTop: 10 }}>{sub}</div> : null}
    </div>
  );
};

const Scene = ({ caption, sub, children }) => (
  <AbsoluteFill style={{ background: INK, alignItems: "center", justifyContent: "center" }}>
    <Caption sub={sub}>{caption}</Caption>
    <div style={{ marginTop: 120, display: "flex", flexDirection: "column", alignItems: "center", gap: 28 }}>
      {children}
    </div>
  </AbsoluteFill>
);

const Logo = ({ size }) => (
  <svg viewBox="79 170 865 682" width={size} height={size * 0.79}>
    <path d="M439 190H576L758 526H597L503 349L258 832H99Z" fill={FG} />
    <path d="M466 591H793L924 832H741L660 675H424Z" fill={FG} />
  </svg>
);

const Title = () => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill style={{ background: INK, alignItems: "center", justifyContent: "center", fontFamily: SANS, color: FG }}>
      <div style={{ opacity: fade(frame, 0), display: "flex", alignItems: "center", gap: 36 }}>
        <Logo size={130} />
        <div style={{ fontSize: 112, fontWeight: 800, letterSpacing: "-0.04em" }}>archetype</div>
      </div>
      <div style={{ opacity: fade(frame, 12), fontSize: 46, color: DIM, marginTop: 24 }}>
        Architecture tests for Python
      </div>
      <div style={{ opacity: fade(frame, 30), fontSize: 38, marginTop: 80 }}>
        Two real bugs from two well-known projects.
      </div>
    </AbsoluteFill>
  );
};

// A source card: what happened, quoted from the project's own history.
const Source = ({ project, meta, quote, link }) => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill style={{ background: INK, alignItems: "center", justifyContent: "center", fontFamily: SANS, color: FG }}>
      <div style={{ width: 1500 }}>
        <div style={{ opacity: fade(frame, 0), fontSize: 30, color: BLUE, fontFamily: MONO }}>{meta}</div>
        <div style={{ opacity: fade(frame, 6), fontSize: 76, fontWeight: 800, letterSpacing: "-0.03em", marginTop: 12 }}>
          {project}
        </div>
        <div style={{ opacity: fade(frame, 20), marginTop: 44, padding: "28px 34px", background: PANEL,
          border: `1px solid ${LINE}`, borderLeft: `5px solid ${RED}`, borderRadius: 12,
          fontFamily: MONO, fontSize: 28, lineHeight: 1.55, color: FG, whiteSpace: "pre-wrap" }}>
          {quote}
        </div>
        <div style={{ opacity: fade(frame, 34), marginTop: 22, fontSize: 26, color: DIM, fontFamily: MONO }}>{link}</div>
      </div>
    </AbsoluteFill>
  );
};

const CHAIN = (text) => ({ text: `        ${text}`, color: RED });

const HTTPIE_210 = [
  { at: 4, cmd: "git checkout 2.1.0 && archetype check ." },
  { at: 40, out: [
    "General",
    "=======",
    { text: "  ✗ no-import-cycles", color: RED, bold: true },
    "    - httpie/cli/argtypes.py:8",
    CHAIN("httpie.cli.argtypes → httpie.sessions → httpie.cli.argtypes"),
    "    - httpie/plugins/__init__.py:10",
    CHAIN("httpie.plugins → httpie.plugins.manager → httpie.plugins"),
    "    - httpie/output/formatters/headers.py:1",
    CHAIN("httpie.output.formatters.headers → httpie.plugins → httpie.output.formatters.headers"),
    "    - httpie/output/formatters/json.py:4",
    CHAIN("httpie.output.formatters.json → httpie.plugins → httpie.output.formatters.json"),
    { text: "    - httpie/output/formatters/colors.py:20", bold: true },
    { text: "        httpie.output.formatters.colors → httpie.plugins → httpie.output.formatters.colors", color: RED, bold: true },
    "  0 passed, 1 failed",
  ] },
];

const HTTPIE_220 = [
  { at: 4, cmd: "git checkout 2.2.0 && archetype check ." },
  { at: 40, out: [
    "General",
    "=======",
    { text: "  ✗ no-import-cycles", color: RED, bold: true },
    "    - httpie/cli/argtypes.py:9",
    CHAIN("httpie.cli.argtypes → httpie.sessions → httpie.cli.argtypes"),
    "  0 passed, 1 failed",
  ] },
];

const REQUESTS_DIFF = [
  [DIM, "@@ -13,6 +13,8 @@ import copy"],
  [DIM, " import time"],
  [DIM, " import calendar"],
  [DIM, " import collections"],
  [GREEN, "+"],
  [GREEN, "+from . import utils"],
  [DIM, " from .compat import cookielib, urlparse, urlunparse, Morsel"],
  [DIM, "  …"],
  [RED, "-        host = self._r.headers['Host']"],
  [GREEN, "+        host = utils.to_native_string(self._r.headers['Host'], encoding='utf-8')"],
];
const Diff = () => {
  const frame = useCurrentFrame();
  return (
    <Window title="requests/cookies.py · commit 2af05979" width={1500}>
      <div style={{ padding: "22px 32px", fontFamily: MONO, fontSize: 27, lineHeight: 1.6, whiteSpace: "pre" }}>
        {REQUESTS_DIFF.map(([color, text], i) => (
          <div key={i} style={{ color, opacity: fade(frame, 6 + i * 3, 8),
            background: text === "+from . import utils" ? "rgba(63,185,80,.14)" : "none" }}>{text}</div>
        ))}
      </div>
    </Window>
  );
};

const REQUESTS_RUN = [
  { at: 4, cmd: "git checkout 2af05979~1 && archetype check ." },
  { at: 34, out: [{ text: "  ✓ no-import-cycles", color: GREEN }, ""] },
  { at: 56, cmd: "git checkout 2af05979 && archetype check ." },
  { at: 88, out: [
    { text: "  ✗ no-import-cycles", color: RED, bold: true },
    "    - requests/cookies.py:17",
    CHAIN("requests.cookies → requests.utils → requests.cookies"),
    "  0 passed, 1 failed",
  ] },
];

const CI = () => {
  const frame = useCurrentFrame();
  return CI_SHOT ? (
    <Img src={staticFile(CI_SHOT)} style={{ width: 1500, borderRadius: 14, border: `1px solid ${LINE}`,
      opacity: fade(frame, 4) }} />
  ) : null;
};

// `archetype init . --infer` on each project's default branch, 2026-12-08.
const PROJECTS = [
  ["pallets/flask", 22, 67], ["psf/requests", 18, 58], ["encode/httpx", 22, 79],
  ["pallets/click", 16, 52], ["pallets/werkzeug", 53, 186], ["pallets/jinja", 24, 70],
  ["psf/black", 39, 118], ["pytest-dev/pytest", 78, 391], ["Textualize/rich", 104, 402],
  ["pydantic/pydantic", 64, 243], ["pypa/pip", 421, 1629], ["fastapi/fastapi", 533, 603],
];
const Projects = () => {
  const frame = useCurrentFrame();
  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 360px)", gap: 22 }}>
      {PROJECTS.map(([name, modules, imports], i) => (
        <div key={name} style={{ background: PANEL, border: `1px solid ${LINE}`, borderRadius: 14,
          padding: "22px 24px", opacity: fade(frame, 6 + i * 3, 10),
          transform: `translateY(${(1 - fade(frame, 6 + i * 3, 10)) * 14}px)` }}>
          <div style={{ fontFamily: MONO, fontSize: 25, color: FG }}>{name}</div>
          <div style={{ fontFamily: SANS, fontSize: 22, color: DIM, marginTop: 10 }}>
            {modules} modules · {imports.toLocaleString("en-US")} imports
          </div>
        </div>
      ))}
    </div>
  );
};

const End = () => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill style={{ background: INK, alignItems: "center", justifyContent: "center", fontFamily: SANS, color: FG }}>
      <div style={{ opacity: fade(frame, 0), display: "flex", alignItems: "center", gap: 26 }}>
        <Logo size={84} />
        <div style={{ fontSize: 72, fontWeight: 800, letterSpacing: "-0.04em" }}>archetype</div>
      </div>
      <div style={{ opacity: fade(frame, 10), fontSize: 44, color: DIM, marginTop: 24 }}>
        Catch it in the pull request, not in a bug report.
      </div>
      <div style={{ opacity: fade(frame, 24), marginTop: 64, fontFamily: MONO, fontSize: 42,
        background: PANEL, padding: "20px 40px", borderRadius: 14, border: `1px solid ${LINE}` }}>
        <span style={{ color: BLUE }}>$ </span>pip install archetype-py
      </div>
      <div style={{ opacity: fade(frame, 36), marginTop: 40, fontSize: 30, color: DIM, fontFamily: MONO }}>
        github.com/MossabArektout/archetype-py
      </div>
    </AbsoluteFill>
  );
};

const SCENES = [
  [Title, 85],
  [() => <Source meta="HTTPie 2.1.0 · issue #925 · May 2020" project="A user can't import HTTPie's color formatter"
    quote={"ImportError: cannot import name 'ColorFormatter' from partially initialized\nmodule 'httpie.output.formatters.colors' (most likely due to a circular import)"}
    link="github.com/httpie/cli/issues/925" />, 150],
  [() => <Scene caption="archetype on HTTPie 2.1.0" sub={'One rule: no_cycles("httpie.**")'}>
    <Terminal title="~/httpie" steps={HTTPIE_210} width={1640} fontSize={24} minHeight={560} /></Scene>, 200],
  [() => <Scene caption="2.2.0 fixed the plugin cycles" sub="archetype still finds the one that was left">
    <Terminal title="~/httpie" steps={HTTPIE_220} width={1300} minHeight={300} /></Scene>, 130],
  [() => <Source meta="Requests · PR #3598 · September 2016" project="One commit adds one import"
    quote={"Next commit, same day:\n\"Move to_native_string to _internal_utils.py to avoid circular dependency\""}
    link="github.com/psf/requests · commits 2af05979 and f002b730" />, 140],
  [() => <Scene caption="The import that created the cycle" sub="requests/cookies.py, line 17"><Diff /></Scene>, 140],
  [() => <Scene caption="archetype flags that exact commit" sub={'One rule: no_cycles("requests.*")'}>
    <Terminal title="~/requests" steps={REQUESTS_RUN} width={1400} minHeight={380} /></Scene>, 190],
  ...(CI_SHOT ? [[() => <Scene caption="In CI, the pull request fails" sub="The same commit, replayed as a PR"><CI /></Scene>, 150]] : []),
  [() => <Scene caption="It works on the projects you already use" sub="archetype init --infer on each main branch, December 2026"><Projects /></Scene>, 150],
  [End, 130],
];

const FADE = 10;
const Fader = ({ length, first, children }) => {
  const frame = useCurrentFrame();
  const out = interpolate(frame, [length - FADE, length], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return <AbsoluteFill style={{ opacity: Math.min(first ? 1 : fade(frame, 0, FADE), out) }}>{children}</AbsoluteFill>;
};

export const DURATION = SCENES.reduce((sum, [, length]) => sum + length, 0);

export const Demo = () => {
  let from = 0;
  return (
    <AbsoluteFill style={{ background: INK }}>
      {SCENES.map(([Component, length], i) => {
        const start = from;
        from += length;
        return (
          <Sequence key={i} from={start} durationInFrames={length}>
            <Fader length={length} first={i === 0}><Component /></Fader>
          </Sequence>
        );
      })}
    </AbsoluteFill>
  );
};
