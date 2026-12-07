// Display helpers only: every amount shown comes from the server's pricing engine.

export function inr(value, { paise = false } = {}) {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  return "INR " + n.toLocaleString("en-IN", {
    minimumFractionDigits: paise ? 2 : 0,
    maximumFractionDigits: paise ? 2 : 0,
  });
}

export function lakh(value) {
  const n = Number(value) / 100000;
  return `INR ${n.toLocaleString("en-IN")} lakh`;
}

export function factor(value) {
  return Number(value).toFixed(2);
}

export function formatDate(iso) {
  if (!iso) return "—";
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}
