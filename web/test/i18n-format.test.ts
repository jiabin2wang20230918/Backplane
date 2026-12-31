import { describe, expect, test } from "bun:test";
import { interpolate } from "../src/i18n-format";

describe("i18n interpolate", () => {
  test("Chinese count and select messages", () => {
    expect(interpolate("{n, plural, other {# 个项目}}", { n: 1 })).toBe("1 个项目");
    expect(interpolate("{n, number} {kind, select, other {天}}", { n: 2, kind: "many" })).toBe("2 天");
    expect(interpolate("{kind, select, many {共 {n} 项} other {}}", { n: 2, kind: "many" })).toBe("共 2 项");
  });

  test("inserts $& and other regex replacement tokens literally", () => {
    expect(interpolate("Answered: {answer}", { answer: "$&" })).toBe("Answered: $&");
    expect(interpolate("Answered: {answer}", { answer: "$$ $` $' $1" })).toBe("Answered: $$ $` $' $1");
  });

  test("does not re-interpolate placeholder tokens inside variable values", () => {
    expect(interpolate("Finished {time} · {dur}", { time: "{dur}", dur: "3s" })).toBe("Finished {dur} · 3s");
  });
});
