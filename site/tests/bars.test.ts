import { describe, expect, it } from "vitest";
import { barWidth } from "@/lib/bars";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { BarList } from "@/components/site/bar-list";
import { Bars } from "@/components/site/kit";

describe("barWidth", () => {
  it("scales against the maximum", () => {
    expect(barWidth(50, 100)).toBe(50);
    expect(barWidth(23.5, 44)).toBeCloseTo(53.409, 2);
  });
  it("clamps to 0..100", () => {
    expect(barWidth(-4, 100)).toBe(0);
    expect(barWidth(180, 100)).toBe(100);
  });
  it("never returns NaN or Infinity", () => {
    expect(barWidth(5, 0)).toBe(0);
    expect(barWidth(Number.NaN, 100)).toBe(0);
    expect(barWidth(Number.POSITIVE_INFINITY, 100)).toBe(0);
  });
});

it("renders actual bar widths in server HTML for both bar components", () => {
  const barList = renderToStaticMarkup(createElement(BarList, {
    caption: "Scores",
    max: 100,
    rows: [{ label: "Aletheore", value: 50, display: "50%", other: { label: "Other", value: 25, display: "25%" } }],
  }));
  const bars = renderToStaticMarkup(createElement(Bars, {
    title: "Scores",
    max: 100,
    rows: [{ label: "Aletheore", v: 40, display: "40%" }],
  }));
  expect(barList.match(/style="width:50%;--w:50%"/)).not.toBeNull();
  expect(barList.match(/style="width:25%;--w:25%"/)).not.toBeNull();
  expect(bars.match(/style="width:40%;--w:40%"/)).not.toBeNull();
});
