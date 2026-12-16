import { useEffect, useState } from "react";

import { deleteIncident, getIncident, listIncidents, renameIncident, sendMessage } from "./api";
import ChatInput from "./components/ChatInput";
import IncidentList from "./components/IncidentList";
import MessageList from "./components/MessageList";

// Which theme to start with: the one the user picked last time, or the one of the computer.
function firstTheme() {
  try {
    const saved = localStorage.getItem("theme");
    if (saved === "light" || saved === "dark") {
      return saved;
    }
  } catch (error) {
    // the browser can block localStorage; then we just use the theme of the computer
  }
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

// The main screen: the list of incidents on the left and the chat on the right. It talks to the API.
export default function App() {
  // The conversation: a list of { role: "user" or "assistant", content: "text" }.
  // The messages of the system also keep the report (for the sources) and the seconds it took.
  const [messages, setMessages] = useState([]);
  // The id of the incident. The API creates it with the first message; the next messages send it back.
  const [incidentId, setIncidentId] = useState(null);
  // The saved incidents shown on the left.
  const [incidents, setIncidents] = useState([]);
  // true while the API is investigating (it can take a few minutes)
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  // "light" or "dark"
  const [theme, setTheme] = useState(firstTheme);

  // When the theme changes, tell the page (the CSS reads it) and remember it for the next visit.
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem("theme", theme);
    } catch (error) {
      // not saving is fine
    }
  }, [theme]);

  // Asks the API for the saved incidents and updates the list on the left.
  async function refreshIncidents() {
    try {
      setIncidents(await listIncidents());
    } catch (err) {
      setError(err.message);
    }
  }

  // Loads the list when the page opens.
  useEffect(() => {
    refreshIncidents();
  }, []);

  // An alert creates an incident without this screen knowing, so we ask for the list again every 5 seconds.
  // A failure here is ignored: the next try is soon, and the actions of the user still show their own errors.
  useEffect(() => {
    const timer = setInterval(async () => {
      try {
        setIncidents(await listIncidents());
      } catch (error) {
        // the API is off or restarting
      }
    }, 5000);
    return () => clearInterval(timer);
  }, []);

  // An alert is investigated in the background: the list says when the open incident is still being investigated.
  const openStatus = incidents.find((incident) => incident.incident_id === incidentId)?.status;
  const investigating = openStatus === "investigating";

  // When that investigation ends, loads the conversation again to show the answer.
  useEffect(() => {
    const waitingAnswer = messages.length > 0 && messages[messages.length - 1].role === "user";
    if (openStatus && !investigating && waitingAnswer && !loading) {
      handleOpen(incidentId);
    }
  }, [openStatus]);

  // Runs when the user sends a message.
  async function handleSend(text) {
    // 1. Show the message of the user right away.
    setMessages((current) => [...current, { role: "user", content: text }]);
    setError("");
    setLoading(true);

    try {
      // 2. Ask the API.
      const data = await sendMessage(text, incidentId);

      // 3. Keep the incident_id and show the answer of the system.
      setIncidentId(data.incident_id);
      const answer = { role: "assistant", content: data.report.message, report: data.report, seconds: data.seconds };
      setMessages((current) => [...current, answer]);

      // 4. The incident is saved now, so the list on the left changes.
      refreshIncidents();
    } catch (err) {
      // The API did not save this message, so we remove it and the user can send it again.
      setMessages((current) => current.slice(0, -1));
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  // Runs when the user clicks an incident of the list: shows its saved conversation.
  // The next message continues this incident, because we keep its incident_id.
  async function handleOpen(id) {
    setError("");
    try {
      const incident = await getIncident(id);
      setMessages(incident.messages);
      setIncidentId(incident.incident_id);
    } catch (err) {
      setError(err.message);
    }
  }

  // Runs when the user gives a new title to an incident of the list.
  async function handleRename(id, title) {
    setError("");
    try {
      await renameIncident(id, title);
      refreshIncidents();
    } catch (err) {
      setError(err.message);
    }
  }

  // Runs when the user deletes an incident of the list.
  async function handleDelete(id) {
    setError("");
    try {
      await deleteIncident(id);
      // If the incident was open, the chat goes back to the empty screen.
      if (id === incidentId) {
        handleNewConversation();
      }
      refreshIncidents();
    } catch (err) {
      setError(err.message);
    }
  }

  // Starts again: the next message creates a new incident.
  function handleNewConversation() {
    setMessages([]);
    setIncidentId(null);
    setError("");
  }

  return (
    <div className="layout">
      <IncidentList incidents={incidents} currentId={incidentId} onOpen={handleOpen} onRename={handleRename} onDelete={handleDelete} disabled={loading} />

      <div className="app">
        <header className="header">
          <h1>🛠️ Incident Copilot</h1>
          <div className="header-buttons">
            <button onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
              {theme === "dark" ? "☀️ Light" : "🌙 Dark"}
            </button>
            <button onClick={handleNewConversation} disabled={loading}>
              New conversation
            </button>
          </div>
        </header>

        <MessageList messages={messages} loading={loading || investigating} onOpenIncident={handleOpen} />

        {error && <p className="error">Something went wrong: {error}</p>}

        <ChatInput onSend={handleSend} disabled={loading || investigating} />
      </div>
    </div>
  );
}
