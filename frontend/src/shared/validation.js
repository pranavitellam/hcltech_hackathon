// Client-side copies of the server rules in backend/app/auth/schemas.py, so the form
// shows inline errors before it is submitted. The server stays the authority and its
// messages are identical.

const NAME = /^[A-Za-z][A-Za-z .'-]{1,119}$/;
const PAN = /^[A-Z]{5}[0-9]{4}[A-Z]$/;
const PIN = /^[1-9][0-9]{5}$/;
const MOBILE = /^[6-9][0-9]{9}$/;
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export function normaliseMobile(value) {
  let digits = value.replace(/[\s-]/g, "");
  if (digits.startsWith("+91")) digits = digits.slice(3);
  else if (digits.length === 12 && digits.startsWith("91")) digits = digits.slice(2);
  return digits;
}

export function ageOn(dobIso, on = new Date()) {
  const dob = new Date(`${dobIso}T00:00:00`);
  let age = on.getFullYear() - dob.getFullYear();
  const beforeBirthday = on.getMonth() < dob.getMonth() || (on.getMonth() === dob.getMonth() && on.getDate() < dob.getDate());
  if (beforeBirthday) age -= 1;
  return age;
}

export function passwordProblem(value) {
  const missing = [];
  if (value.length < 8) missing.push("at least 8 characters");
  if (!/[A-Z]/.test(value)) missing.push("an uppercase letter");
  if (!/[a-z]/.test(value)) missing.push("a lowercase letter");
  if (!/[0-9]/.test(value)) missing.push("a number");
  if (!/[^A-Za-z0-9]/.test(value)) missing.push("a symbol");
  if (missing.length) {
    const last = missing.pop();
    return `Password needs ${missing.length ? `${missing.join(", ")} and ` : ""}${last}.`;
  }
  if (value.length > 64) return "Password can be at most 64 characters.";
  return null;
}

const rules = {
  full_name: (v) => (NAME.test(v.trim().replace(/\s+/g, " ")) ? null
    : "Enter your full name as on your PAN card (letters, spaces, . ' and - only)."),
  dob: (v) => {
    if (!v) return "This field is required.";
    const age = ageOn(v);
    if (new Date(`${v}T00:00:00`) >= new Date()) return "Date of birth must be in the past.";
    if (age < 18) return "You must be at least 18 years old to buy a policy.";
    if (age > 100) return "Check the date of birth.";
    return null;
  },
  mobile: (v) => (MOBILE.test(normaliseMobile(v)) ? null
    : "Enter a 10-digit Indian mobile number starting with 6, 7, 8 or 9."),
  email: (v) => (EMAIL.test(v.trim()) ? null : "Enter a valid email address."),
  pan: (v) => {
    const pan = v.replace(/\s/g, "").toUpperCase();
    if (pan.length !== 10) return `PAN must have 10 characters; you entered ${pan.length}.`;
    return PAN.test(pan) ? null : "PAN format is 5 letters, 4 digits, then 1 letter (for example ABCDE1234F).";
  },
  pin_code: (v) => (PIN.test(v.trim()) ? null : "Enter a 6-digit PIN code."),
  password: (v) => passwordProblem(v),
  confirm_password: (v, form) => (v === form.password ? null : "Passwords do not match."),
  consent_terms: (v) => (v ? null : "Accept the terms and privacy policy to continue."),
  consent_kyc: (v) => (v ? null : "Consent to the KYC check is required to buy a policy."),
};

export function validateField(name, form) {
  const rule = rules[name];
  return rule ? rule(form[name], form) : null;
}

export function validateRegistration(form) {
  const errors = {};
  for (const name of Object.keys(rules)) {
    const message = validateField(name, form);
    if (message) errors[name] = message;
  }
  return errors;
}
