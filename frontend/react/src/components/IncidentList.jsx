import { useEffect, useState } from "react";

// The list of saved incidents, on the left of the screen. Click one to open its conversation.
// Each incident has a "⋯" button that opens a small menu to rename or delete it.
// incidents = [{ incident_id, title, status, updated_at, ... }], newest first.

// How we call each status on the screen.
const STATUS_LABELS = {
  investigating: "Investigating...",
  failed: "Failed",
  diagnosis: "Diagnosis",
  inconclusive: "Inconclusive",
  questions: "Waiting for answers",
  related_incident: "Already investigating",
};

export default function IncidentList({ incidents, currentId, onOpen, onRename, onDelete, disabled }) {
  // The incident_id whose menu is open (null = no menu open).
  const [menuId, setMenuId] = useState(null);

  // The incident being renamed (null = none) and what is written in its text box.
  const [renamingId, setRenamingId] = useState(null);
  const [newTitle, setNewTitle] = useState("");

  // A click anywhere else on the page closes the menu.
  // (The clicks on the "⋯" button and on the menu itself stop here, see stopPropagation below.)
  useEffect(() => {
    function closeMenu() {
      setMenuId(null);
    }
    document.addEventListener("click", closeMenu);
    return () => document.removeEventListener("click", closeMenu);
  }, []);

  // Opens the menu of this incident, or closes it if it was already open.
  function toggleMenu(event, id) {
    event.stopPropagation();
    setMenuId(menuId === id ? null : id);
  }

  // Turns the title of this incident into a text box.
  function startRename(incident) {
    setMenuId(null);
    setRenamingId(incident.incident_id);
    setNewTitle(incident.title);
  }

  // Enter saves the new title. Escape (or a click outside the box) leaves it as it was.
  function handleRenameKey(event, incident) {
    if (event.key === "Escape") {
      setRenamingId(null);
    }
    if (event.key === "Enter") {
      const title = newTitle.trim();
      setRenamingId(null);
      if (title !== "" && title !== incident.title) {
        onRename(incident.incident_id, title);
      }
    }
  }

  // Asks before deleting, because it cannot be undone.
  function confirmDelete(incident) {
    setMenuId(null);
    if (window.confirm(`Delete "${incident.title}"? This cannot be undone.`)) {
      onDelete(incident.incident_id);
    }
  }

  return (
    <aside className="sidebar">
      <h2>
        <span aria-hidden="true">🗂️</span> Incidents
      </h2>

      {incidents.length === 0 && <p className="hint">No incidents yet.</p>}

      <ul>
        {incidents.map((incident) => (
          <li
            key={incident.incident_id}
            className={incident.incident_id === currentId ? "incident-row current" : "incident-row"}
          >
            {renamingId === incident.incident_id ? (
              <input
                className="rename-input"
                value={newTitle}
                onChange={(event) => setNewTitle(event.target.value)}
                onKeyDown={(event) => handleRenameKey(event, incident)}
                onBlur={() => setRenamingId(null)}
                onFocus={(event) => event.target.select()}
                maxLength={100}
                aria-label="New title"
                autoFocus
              />
            ) : (
              <button className="incident" onClick={() => onOpen(incident.incident_id)} disabled={disabled}>
                <span className="incident-title">{incident.title}</span>
                <small>{STATUS_LABELS[incident.status] || incident.status}</small>
              </button>
            )}

            <button
              className="menu-button"
              onClick={(event) => toggleMenu(event, incident.incident_id)}
              disabled={disabled}
              title="More options"
              aria-label={`More options for ${incident.title}`}
            >
              ⋯
            </button>

            {menuId === incident.incident_id && (
              <div className="menu" onClick={(event) => event.stopPropagation()}>
                <button onClick={() => startRename(incident)}>✏️ Rename</button>
                <button onClick={() => confirmDelete(incident)}>🗑️ Delete</button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </aside>
  );
}
