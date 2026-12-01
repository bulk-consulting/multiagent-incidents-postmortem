import { useEffect, useState } from "react";

// The list of saved incidents, on the left of the screen. Click one to open its conversation.
// Each incident has a "⋯" button that opens a small menu with the option to delete it.
// incidents = [{ incident_id, title, updated_at, kind }], newest first.

// How we call each kind of answer on the screen.
const KIND_LABELS = {
  diagnosis: "Diagnosis",
  inconclusive: "Inconclusive",
  questions: "Waiting for answers",
  related_incident: "Already investigating",
};

export default function IncidentList({ incidents, currentId, onOpen, onDelete, disabled }) {
  // The incident_id whose menu is open (null = no menu open).
  const [menuId, setMenuId] = useState(null);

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

  // Asks before deleting, because it cannot be undone.
  function confirmDelete(incident) {
    setMenuId(null);
    if (window.confirm(`Delete "${incident.title}"? This cannot be undone.`)) {
      onDelete(incident.incident_id);
    }
  }

  return (
    <aside className="sidebar">
      <h2>Incidents</h2>

      {incidents.length === 0 && <p className="hint">No incidents yet.</p>}

      <ul>
        {incidents.map((incident) => (
          <li key={incident.incident_id} className="incident-row">
            <button
              className={incident.incident_id === currentId ? "incident current" : "incident"}
              onClick={() => onOpen(incident.incident_id)}
              disabled={disabled}
            >
              <span className="incident-title">{incident.title}</span>
              <small>{KIND_LABELS[incident.kind] || incident.kind}</small>
            </button>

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
                <button onClick={() => confirmDelete(incident)}>🗑️ Delete</button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </aside>
  );
}
