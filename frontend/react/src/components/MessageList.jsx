import { useEffect, useRef } from "react";

import Loading from "./Loading";
import Message from "./Message";

// Shows the conversation, one bubble per message.
// onOpenIncident(id) is called by the "Open investigation" button of the answer "already under investigation".
export default function MessageList({ messages, loading, onOpenIncident }) {
  // An invisible element at the end of the list. We scroll to it when something new appears.
  const endRef = useRef(null);

  useEffect(() => {
    endRef.current.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  return (
    <main className="messages">
      {messages.length === 0 && (
        <p className="hint">Describe the incident. The system searches similar post-mortems and suggests causes and fixes.</p>
      )}

      {messages.map((message, index) => (
        <Message key={index} message={message} onOpenIncident={onOpenIncident} disabled={loading} />
      ))}

      {loading && <Loading />}

      <div ref={endRef} />
    </main>
  );
}
