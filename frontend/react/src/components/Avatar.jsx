// The round icon beside each bubble: a person for the user and a robot for the system.
export default function Avatar({ role }) {
  return (
    <span className="avatar" aria-hidden="true">
      {role === "user" ? "🧑" : "🤖"}
    </span>
  );
}
