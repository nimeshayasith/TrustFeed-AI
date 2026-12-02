import React, { useState } from "react";
import { createRoot } from "react-dom/client";

const GMAIL_COMPOSE = "https://mail.google.com/mail/?view=cm&fs=1";

function DraftEditor({ originalSubject, originalMessage }) {
  const [subject, setSubject] = useState(originalSubject);
  const [message, setMessage] = useState(originalMessage);
  const [status, setStatus] = useState("");
  const edited = subject !== originalSubject || message !== originalMessage;

  async function copy(value, label) {
    try {
      await navigator.clipboard.writeText(value);
      setStatus(label + " copied.");
    } catch {
      setStatus("Clipboard unavailable. Select and copy the text manually.");
    }
  }

  function reset() {
    setSubject(originalSubject);
    setMessage(originalMessage);
    setStatus("");
  }

  return (
    <details>
      <summary>Edit or copy draft</summary>
      <label>
        Subject
        <input value={subject} onChange={(event) => { setSubject(event.target.value); setStatus(""); }} />
      </label>
      <label>
        Message
        <textarea rows={10} value={message} onChange={(event) => { setMessage(event.target.value); setStatus(""); }} />
      </label>
      {edited && <p className="hint">Edited by you. These changes have not been checked against the sources.</p>}
      <div className="row">
        <button type="button" onClick={() => copy("Subject: " + subject + "\n\n" + message, "Draft")}>Copy draft</button>
        <button type="button" className="secondary" disabled={!edited} onClick={reset}>Reset edits</button>
        <span className="msg" role="status">{status}</span>
      </div>
      <p className="hint">Gmail opens a separate compose window. Copy the subject and message into it and enter the recipient there.</p>
      <div className="row">
        <a href={GMAIL_COMPOSE} target="_blank" rel="noopener noreferrer">Open Gmail compose</a>
        <button type="button" className="secondary" onClick={() => copy(subject, "Subject")}>Copy subject</button>
        <button type="button" className="secondary" onClick={() => copy(message, "Message")}>Copy message</button>
      </div>
    </details>
  );
}

export function mountDraftEditor(container, draft) {
  const root = createRoot(container);
  root.render(<DraftEditor originalSubject={draft.subject}
    originalMessage={draft.segments.map((segment) => segment.text).join("\n\n")} />);
  return () => root.unmount();
}
