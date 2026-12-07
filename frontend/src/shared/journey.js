// The quote journey (who to cover, cover amount, PIN, chosen plans and add-ons) is kept
// in sessionStorage so it survives moving between pages, signing in and a reload (SS-B5).
// Nothing sensitive is stored here; the mobile number from the quick quote only prefills
// the registration form.

import { useCallback, useSyncExternalStore } from "react";

const KEY = "ss_journey";
const listeners = new Set();

export const DEFAULT_JOURNEY = {
  members: [
    { relationship: "self", age: "" },
  ],
  cover: "1000000",
  pin: "",
  mobile: "",
  selected: [],      // up to 3 plan codes for comparison
  addons: [],        // add-on codes chosen on the breakdown page
  pendingSave: null, // a quote request waiting for sign-in
};

let cache = null;

function read() {
  if (cache) return cache;
  try {
    cache = { ...DEFAULT_JOURNEY, ...JSON.parse(sessionStorage.getItem(KEY) || "{}") };
  } catch {
    cache = { ...DEFAULT_JOURNEY };
  }
  return cache;
}

export const readJourney = () => read();

export function updateJourney(patch) {
  cache = { ...read(), ...(typeof patch === "function" ? patch(read()) : patch) };
  sessionStorage.setItem(KEY, JSON.stringify(cache));
  listeners.forEach((l) => l());
}

export function useJourney() {
  const journey = useSyncExternalStore(
    (cb) => { listeners.add(cb); return () => listeners.delete(cb); },
    read,
  );
  const update = useCallback(updateJourney, []);
  return [journey, update];
}

export const MAX_COMPARE = 3;

export function membersParam(members) {
  return members.map((m) => `${m.relationship}:${m.age}`).join(",");
}

export function plansQuery(journey, extra = {}) {
  const p = new URLSearchParams({ members: membersParam(journey.members), cover: journey.cover });
  if (journey.pin) p.set("pin", journey.pin);
  Object.entries(extra).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== false && v !== "") p.set(k, v); });
  return p.toString();
}

export function quoteRequest(journey, planCode) {
  return {
    plan_code: planCode,
    sum_insured: Number(journey.cover),
    members: journey.members.map((m) => ({ relationship: m.relationship, age: Number(m.age) })),
    addons: journey.addons,
    pin_code: journey.pin || null,
  };
}

export const RELATIONSHIP_LABEL = { self: "You", spouse: "Spouse", son: "Son", daughter: "Daughter" };
