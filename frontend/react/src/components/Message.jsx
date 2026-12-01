import ReactMarkdown from "react-markdown";

import Avatar from "./Avatar";
import Sources from "./Sources";

// The links of the answer open in a new tab, so the user does not leave the chat.
function MarkdownLink({ href, children }) {
  return (
    <a href={href} target="_blank" rel="noreferrer">
      {children}
    </a>
  );
}

// One line of the chat: the icon and the bubble.
// message = { role: "user" or "assistant", content: "text", report: {...}, seconds: 73.5 }
// Only the messages of the system have a report and the seconds.
export default function Message({ message }) {
  // What the user wrote is shown as plain text.
  if (message.role === "user") {
    return (
      <div className="row user">
        <Avatar role="user" />
        <div className="bubble user">{message.content}</div>
      </div>
    );
  }

  // The answer of the system is Markdown (titles, bold, lists, links).
  return (
    <div className="row assistant">
      <Avatar role="assistant" />
      <div className="bubble assistant">
        <div className="markdown">
          <ReactMarkdown components={{ a: MarkdownLink }}>{message.content}</ReactMarkdown>
        </div>

        <Sources report={message.report} />

        {/* Messages loaded from a saved incident can have seconds = null */}
        {message.seconds != null && <p className="took">{Math.round(message.seconds)} s</p>}
      </div>
    </div>
  );
}
