import ReactMarkdown from "react-markdown";

import Avatar from "./Avatar";
import OpenIncidentButton from "./OpenIncidentButton";
import Sources from "./Sources";

// The start of a message made from a structured alert (ALERT_MARK in api/services/alert_text.py).
const ALERT_MARK = "🚨 ";

// The links of the answer open in a new tab, so the user does not leave the chat.
function MarkdownLink({ href, children }) {
  return (
    <a href={href} target="_blank" rel="noreferrer">
      {children}
    </a>
  );
}

// The answer "already under investigation" ends with a list of tips. The last tip says what to do if it is
// another problem. The part after "), " is the instruction, so we show it in bold: the user must not miss it.
// Example: "- Se não for o mesmo problema (outro sintoma), responda dizendo o que é diferente..."
//   becomes "- Se não for o mesmo problema (outro sintoma), **responda dizendo o que é diferente...**"
function boldLastTip(content) {
  const lines = content.split("\n");

  // Go from the last line up, until the last line of the list.
  for (let i = lines.length - 1; i >= 0; i--) {
    if (lines[i].startsWith("- ")) {
      const cut = lines[i].lastIndexOf("), ");
      if (cut === -1) {
        // No "), " in this tip: the whole tip is in bold.
        lines[i] = "- **" + lines[i].slice(2) + "**";
      } else {
        const start = cut + 3; // after "), "
        lines[i] = lines[i].slice(0, start) + "**" + lines[i].slice(start) + "**";
      }
      break;
    }
  }

  return lines.join("\n");
}

// True for the answer "already under investigation".
function isRelatedIncident(message) {
  return message.report && message.report.kind === "related_incident";
}

// The text of the answer, ready to show.
function textOf(message) {
  if (isRelatedIncident(message)) {
    return boldLastTip(message.content);
  }
  return message.content;
}

// One line of the chat: the icon and the bubble.
// message = { role: "user" or "assistant", content: "text", report: {...}, seconds: 73.5 }
// Only the messages of the system have a report and the seconds.
// onOpenIncident(id) opens a saved incident; disabled = true while the system is investigating.
export default function Message({ message, onOpenIncident, disabled }) {
  // What the user wrote is shown as plain text.
  if (message.role === "user") {
    return (
      <div className="row user">
        <Avatar role="user" />
        <div className="bubble user">
          {message.content.startsWith(ALERT_MARK) && <p className="alert-origin">🚨 Monitoring Alert</p>}
          {/* The mark is already in the line above, so the text of an alert is shown without it */}
          {message.content.startsWith(ALERT_MARK) ? message.content.slice(ALERT_MARK.length) : message.content}
        </div>
      </div>
    );
  }

  // The answer of the system is Markdown (titles, bold, lists, links).
  return (
    <div className="row assistant">
      <Avatar role="assistant" />
      <div className="bubble assistant">
        {/* "related": bigger titles in this answer, so they stand out from the bold tip at the end */}
        <div className={isRelatedIncident(message) ? "markdown related" : "markdown"}>
          <ReactMarkdown components={{ a: MarkdownLink }}>{textOf(message)}</ReactMarkdown>
        </div>

        <Sources report={message.report} />

        <OpenIncidentButton report={message.report} onOpen={onOpenIncident} disabled={disabled} />

        {/* Messages loaded from a saved incident can have seconds = null */}
        {message.seconds != null && <p className="took">{Math.round(message.seconds)} s</p>}
      </div>
    </div>
  );
}
