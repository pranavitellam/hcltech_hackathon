import { useCallback, useEffect, useState } from "react";
import { api } from "../shared/api.js";
import Field from "../shared/Field.jsx";
import { passwordProblem } from "../shared/validation.js";

const ROLES = [
  ["claims_officer", "Claims officer"],
  ["senior_claims_manager", "Senior claims manager"],
  ["underwriter", "Underwriter"],
  ["admin", "Admin"],
];
const EMPTY = { display_name: "", email: "", role: "claims_officer", password: "" };

export default function UsersPage() {
  const [filter, setFilter] = useState("staff");
  const [page, setPage] = useState(null);
  const [form, setForm] = useState(EMPTY);
  const [errors, setErrors] = useState({});
  const [message, setMessage] = useState(null);

  const load = useCallback(() => {
    api(`/api/admin/users?role=${filter}&limit=50`).then(setPage).catch((err) => setMessage(err.message));
  }, [filter]);
  useEffect(load, [load]);

  async function createStaff(event) {
    event.preventDefault();
    const problem = passwordProblem(form.password);
    if (problem) return setErrors({ password: problem });
    try {
      const user = await api("/api/admin/staff", { method: "POST", body: form });
      setMessage(`Created ${user.display_name}.`);
      setForm(EMPTY);
      setErrors({});
      load();
    } catch (err) {
      setErrors(err.fieldErrors);
      setMessage(err.message);
    }
  }

  const set = (name) => (e) => setForm((f) => ({ ...f, [name]: e.target.value }));

  return (
    <>
      <h1>Users</h1>
      <div className="row">
        <label htmlFor="filter">Show</label>
        <select id="filter" value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="staff">Staff</option>
          <option value="admin">Admins</option>
          <option value="customer">Customers</option>
        </select>
      </div>
      <table className="table">
        <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Mobile</th><th>Status</th></tr></thead>
        <tbody>
          {page?.items.map((u) => (
            <tr key={u.id}><td>{u.display_name}</td><td>{u.email}</td><td>{u.role}</td>
              <td>{u.mobile_masked || "—"}</td><td>{u.status}</td></tr>
          ))}
        </tbody>
      </table>

      <h2>Create a staff account</h2>
      <p className="muted">Staff accounts can only be created here or by the seed script, never by public sign-up.</p>
      <form className="card" onSubmit={createStaff} noValidate>
        {message && <p className="banner">{message}</p>}
        <Field id="display_name" label="Name" value={form.display_name} onChange={set("display_name")} error={errors.display_name} />
        <Field id="staff_email" label="Email" type="email" value={form.email} onChange={set("email")} error={errors.email} />
        <Field id="role" label="Role" error={errors.role}>
          <select id="role" value={form.role} onChange={set("role")}>
            {ROLES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </Field>
        <Field id="staff_password" label="Temporary password" type="password" value={form.password}
               onChange={set("password")} error={errors.password} />
        <button className="button" type="submit">Create account</button>
      </form>
    </>
  );
}
