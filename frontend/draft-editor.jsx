import React, { useState } from "react";
import { createRoot } from "react-dom/client";

const GMAIL_COMPOSE = "https://mail.google.com/mail/?view=cm&fs=1";
const MAX_COMPOSE_URL_LENGTH = 6000;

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

  function openGmail() {
    const url = new URL(GMAIL_COMPOSE);
    url.searchParams.set("su", subject);
    url.searchParams.set("body", message);
    if (url.href.length > MAX_COMPOSE_URL_LENGTH) {
      window.open(GMAIL_COMPOSE, "_blank", "noopener,noreferrer");
      setStatus("This draft is too long to prefill. Use Copy subject and Copy message, then paste them in Gmail.");
      return;
    }
    window.open(url.href, "_blank", "noopener,noreferrer");
    setStatus("If Gmail opens without your draft, use Copy subject and Copy message to paste it.");
  }

  return (
    <>
      <div className="row">
        <button type="button" onClick={openGmail}>Open draft in Gmail</button>
        <button type="button" className="secondary" onClick={() => copy(subject, "Subject")}>Copy subject</button>
        <button type="button" className="secondary" onClick={() => copy(message, "Message")}>Copy message</button>
      </div>
      <p className="hint">Opening the draft shares its subject and message with Gmail. Add the recipient and review the email there before sending.</p>
      <p className="msg" role="status">{status}</p>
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
      </div>
      </details>
    </>
  );
}

export function mountDraftEditor(container, draft) {
  const root = createRoot(container);
  root.render(<DraftEditor originalSubject={draft.subject}
    originalMessage={draft.segments.map((segment) => segment.text).join("\n\n")} />);
  return () => root.unmount();
}
