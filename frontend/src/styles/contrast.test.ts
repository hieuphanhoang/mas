// Text contrast of the theme tokens (AGENT-010 #3): every pair used for normal-size text must reach
// WCAG AA (4.5:1) in both themes, on every backdrop a panel can sit on.
import tokens from "./tokens.css?raw";

type Rgba = [number, number, number, number];

function block(selector: string): Record<string, string> {
  const start = tokens.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`${selector} not found in tokens.css (${tokens.length} chars read)`);
  const body = tokens.slice(start, tokens.indexOf("}", start));
  return Object.fromEntries([...body.matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}
const dark = block(":root");
const light = { ...dark, ...block(':root[data-theme="light"]') };

function parse(c: string): Rgba {
  const hex = /^#([0-9a-f]{6})$/i.exec(c);
  if (hex) return [0, 2, 4].map((i) => parseInt(hex[1].slice(i, i + 2), 16)).concat(1) as Rgba;
  const rgba = /^rgba\(([^)]+)\)$/.exec(c);
  if (rgba) return rgba[1].split(",").map(Number) as Rgba;
  throw new Error(`not a colour: ${c}`);
}
const over = (top: Rgba, under: Rgba): Rgba => [0, 1, 2].map((i) => top[i] * top[3] + under[i] * (1 - top[3])).concat(1) as Rgba;
const lum = ([r, g, b]: Rgba) => {
  const ch = (v: number) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b);
};
const ratio = (a: Rgba, b: Rgba) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

describe.each([["dark", dark], ["light", light]] as const)("%s theme", (_name, t) => {
  const c = (v: string) => parse(t[v]);
  const page = [c("--bg0"), c("--bg1"), over(c("--glow-a"), c("--bg0"))];
  const backdrops = page.flatMap((b) => [b, over(c("--surface"), b), over(c("--surface-2"), b)]);

  test.each(["--ink", "--ink-2", "--faint"])("%s text reads on every page and panel backdrop", (v) => {
    const worst = Math.min(...backdrops.map((b) => ratio(c(v), b)));
    expect(worst).toBeGreaterThanOrEqual(4.5);
  });

  test.each(["--primary-a", "--primary-b"])("primary button label reads on gradient stop %s", (v) => {
    expect(ratio(c("--chart-ink"), c(v))).toBeGreaterThanOrEqual(4.5);
  });
});
