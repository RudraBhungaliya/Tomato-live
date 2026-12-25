import { expect, test } from "vitest";
import { describeEvent, duration, secondsUntil, stepIndex } from "./lib";

test("durations never go negative", () => {
  expect(duration(125)).toBe("2:05");
  expect(duration(-3)).toBe("0:00");
});

test("offers name the round and at most three riders", () => {
  const names = ["Eval Rider 001", "Eval Rider 002", "Eval Rider 003", "Eval Rider 004"];
  const event = { type: "OFFER_SENT", data: { round: 2, rider_names: names } };
  expect(describeEvent(event).detail).toBe("Round 2: Rider 001, Rider 002, Rider 003 +1");
});

test("unknown events are still shown", () => {
  expect(describeEvent({ type: "NEW_THING", data: {} }).label).toBe("NEW_THING");
});

test("steps follow the order, and stop where a cancelled one stopped", () => {
  expect(stepIndex("PLACED", [])).toBe(0);
  expect(stepIndex("PREPARING", [])).toBe(1);
  expect(stepIndex("DELIVERED", [])).toBe(4);
  const events = [{ type: "ORDER_PLACED" }, { type: "ORDER_ACCEPTED" }, { type: "ORDER_CANCELLED" }];
  expect(stepIndex("CANCELLED", events)).toBe(1);
});

test("expired offers count below zero", () => {
  expect(secondsUntil("2026-01-01T00:00:30Z", Date.parse("2026-01-01T00:00:31Z"))).toBe(-1);
});
