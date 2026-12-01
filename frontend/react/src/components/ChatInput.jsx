import { useState } from "react";

// The box where the user writes, and the send button.
export default function ChatInput({ onSend, disabled }) {
  const [text, setText] = useState("");

  function send() {
    const message = text.trim();
    if (message === "") {
      return;
    }
    onSend(message);
    setText("");
  }

  // Enter sends the message. Shift+Enter writes a new line.
  function handleKeyDown(event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      send();
    }
  }

  return (
    <div className="input-row">
      <textarea
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="Ex.: since 9:40 PM, PUT /objects returns 401 Unauthorized..."
        rows={2}
        disabled={disabled}
      />
      <button onClick={send} disabled={disabled}>
        Send
      </button>
    </div>
  );
}
