import { useEffect, useState } from "react";

import Avatar from "./Avatar";

// The bubble that shows while the API investigates. The agents can take a few minutes,
// so it shows a spinner and how many seconds have passed: the user sees that it is not stuck.
export default function Loading() {
  const [seconds, setSeconds] = useState(0);

  // Adds one second every second. When the bubble disappears, the timer is stopped.
  useEffect(() => {
    const timer = setInterval(() => setSeconds((current) => current + 1), 1000);
    return () => clearInterval(timer);
  }, []);

  return (
    <div className="row assistant">
      <Avatar role="assistant" />
      <div className="bubble assistant loading">
        <span className="spinner" aria-hidden="true" />
        <span>Investigating the incident... {seconds} s</span>
        <small>The agents can take a few minutes.</small>
      </div>
    </div>
  );
}
