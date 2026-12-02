// All the calls to the FastAPI API are in this file. The rest of the app never uses fetch directly.

// 127.0.0.1 and not "localhost": on Windows, "localhost" tries IPv6 first and each failed try takes seconds.
const API_URL = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000/api/v1";

// Sends one message of the chat and returns what the API answers: { incident_id, seconds, report }.
// The first message of a conversation creates the incident (POST /incidents).
// The next ones go to that incident (POST /incidents/{incident_id}).
export async function sendMessage(message, incidentId) {
  const path = incidentId ? `/incidents/${incidentId}` : "/incidents";
  return callApi(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message: message }),
  });
}

// The list of saved incidents, newest first: [{ incident_id, title, status, updated_at, ... }].
export function listIncidents() {
  return callApi("/incidents");
}

// One saved incident with its whole conversation: { incident_id, title, messages: [...] }.
export function getIncident(incidentId) {
  return callApi(`/incidents/${incidentId}`);
}

// Changes the title of a saved incident. The API answers 204 (no content).
export function renameIncident(incidentId, title) {
  return callApi(`/incidents/${incidentId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: title }),
  });
}

// Deletes a saved incident. The API answers 204 (no content).
export function deleteIncident(incidentId) {
  return callApi(`/incidents/${incidentId}`, { method: "DELETE" });
}

// Does the call and returns the JSON. If something goes wrong, it throws an Error with a text for the user.
async function callApi(path, options) {
  let response;
  try {
    response = await fetch(`${API_URL}${path}`, options);
  } catch (error) {
    // fetch fails like this when the API is off (or when CORS blocks the call)
    throw new Error(`The API does not answer at ${API_URL}. Is it running?`);
  }

  if (!response.ok) {
    // FastAPI sends the reason of the error in "detail"
    const data = await response.json().catch(() => ({}));
    throw new Error(data.detail || `Error ${response.status}`);
  }
  // 204 has no body, so there is no JSON to read
  if (response.status === 204) {
    return null;
  }
  return response.json();
}
