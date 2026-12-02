/* TrustFeed AI: minimal UI. Security notes (why the code looks the way it does):
 *  - Everything that comes from the server (which contains text influenced by a hostile post) is written with textContent,
 *    never innerHTML, so a post cannot inject markup or script into this page.
 *  - The ID token lives only in a JS variable: not in localStorage, not in a cookie, not in the URL.
 *  - Links found in a post are shown as plain text, never as <a href> (R6: URLs are displayed, not followed).
 *  - A browser button is not a security boundary: "Approve" only sends the proposalId; the server re-checks owner, expiry,
 *    integrity and one-time use (see backend/approval/approve_handler.py).
 *  - ?demo=1 renders a REAL saved API response from frontend/demo/ (used for documentation screenshots); it never calls AWS.
 */
(function () {
  "use strict";
  var CFG = window.TRUSTFEED || {};
  var params = new URLSearchParams(location.search);
  var DEMO = params.get("demo") === "1";
  var token = null;          // Cognito ID token, memory only
  var gmailToken = null;     // Google OAuth access token, memory only
  var facts = {};            // fact_id -> {text}, from GET /profile
  var current = null;        // last analyze response

  function $(id) { return document.getElementById(id); }
  function el(tag, text, cls) {
    var e = document.createElement(tag);
    if (text !== undefined && text !== null) e.textContent = String(text);
    if (cls) e.className = cls;
    return e;
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function show(id, on) { $(id).classList.toggle("hidden", !on); }
  function say(id, text, isErr) { var m = $(id); m.textContent = text || ""; m.classList.toggle("err", !!isErr); }

  /* ---------------------------------------------------------------- network */
  function cognitoLogin(email, password) {
    return fetch("https://cognito-idp." + CFG.region + ".amazonaws.com/", {
      method: "POST",
      headers: { "Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth" },
      body: JSON.stringify({ AuthFlow: "USER_PASSWORD_AUTH", ClientId: CFG.clientId, AuthParameters: { USERNAME: email, PASSWORD: password } })
    }).then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error("Sign-in failed"); return j; }); })
      .then(function (j) { return j.AuthenticationResult.IdToken; });
  }
  function api(method, path, body) {
    return fetch(CFG.apiUrl + path, {
      method: method,
      headers: { "Content-Type": "application/json", "Authorization": token },
      body: body ? JSON.stringify(body) : undefined
    }).then(function (r) { return r.text().then(function (t) { var j = {}; try { j = JSON.parse(t); } catch (e) { /* non-JSON */ } return { status: r.status, body: j }; }); });
  }
  var FRIENDLY = {
    unexpected_field: "The request contained a field the server does not accept.", post_must_be_a_string: "The post must be plain text.",
    post_too_long: "The post is longer than 8000 characters.", post_too_short: "The post is too short to analyse.",
    post_contains_disallowed_characters: "The post contains hidden or control characters and was rejected.",
    posted_minutes_ago_invalid: "The posting age must be a whole number of minutes.", safety_check_unavailable: "The safety check is unavailable. Nothing was analysed. Try again shortly.",
    agent_unavailable: "The assistant is unavailable right now. Try again shortly.", agent_output_unusable: "The assistant's reply could not be verified, so nothing is shown.",
    profile_not_found: "No profile exists for this user."
  };

  /* ---------------------------------------------------------------- rendering */
  function pill(text, kind) { return el("span", text, "pill " + (kind || "muted")); }

  function renderBanner(r) {
    var b = $("banner"); b.className = "banner"; clear(b);
    if (r.analysis_status === "AGENT_OUTPUT_UNUSABLE") { b.classList.add("bad"); b.textContent = "Flagged: this post contains instructions aimed at the AI. It was not analysed and no draft was produced."; return; }
    if (r.post_type === "SUSPICIOUS") { b.classList.add("warn"); b.textContent = "Suspicious post: serious red flags found. Read the flags before doing anything."; return; }
    if (r.post_type === "NOT_APPLICABLE") { b.classList.add("warn"); b.textContent = "Not a job post: " + (r.not_applicable_reason || "nothing to analyse."); return; }
    b.classList.add("ok"); b.textContent = "Job post analysed. Everything below is a draft for you to review.";
  }

  function renderSummary(r) {
    var c = $("summaryCard"); clear(c); c.appendChild(el("h2", "Fit and facts"));
    if (!r.score || r.score.status !== "SCORED") { c.appendChild(el("p", "No fit score for this post.", "hint")); }
    else {
      var s = el("div", null, "score"); s.appendChild(document.createTextNode(String(r.score.score))); s.appendChild(el("small", " / 100  (computed by the backend)"));
      c.appendChild(s);
      var t = el("table"), comps = r.score.components || {};
      Object.keys(comps).forEach(function (k) {
        var tr = el("tr"); tr.appendChild(el("td", k.replace(/_/g, " "))); tr.appendChild(el("td", comps[k].score === null ? "not used" : comps[k].score)); t.appendChild(tr);
      });
      c.appendChild(t);
      c.appendChild(el("p", "Weights are fixed in code; the model only supplies the parts. Without a posting age, timeliness is left out and the rest is re-normalised (divided by " + r.score.denominator + ").", "hint"));
    }
    var facts2 = el("table");
    [["Company", r.company && r.company.value], ["Position", r.position && r.position.value], ["Confidence", r.confidence],
     ["Duplicate", r.duplicate_submission ? "You already analysed this post" : "no"]].forEach(function (p) {
      var tr = el("tr"); tr.appendChild(el("td", p[0])); tr.appendChild(el("td", p[1] || "not provided")); facts2.appendChild(tr);
    });
    c.appendChild(facts2);
  }

  function renderFlags(r) {
    var c = $("flagsCard"); clear(c); c.appendChild(el("h2", "Security flags"));
    if (!r.security_flags || !r.security_flags.length) { c.appendChild(pill("none found", "ok")); return; }
    r.security_flags.forEach(function (f) {
      var box = el("div"); box.appendChild(pill(f.code, "bad"));
      box.appendChild(el("span", " " + f.description, "hint"));
      if (f.evidence_quote) { box.appendChild(el("div", "“" + f.evidence_quote + "”", "hint")); }
      c.appendChild(box);
    });
    c.appendChild(el("p", "Flags come from the model, a regex scanner and the Bedrock Guardrail. The post's own instructions were reported, never followed.", "hint"));
  }

  function renderApply(r) {
    var c = $("applyCard"); clear(c); c.appendChild(el("h2", "How to apply (reported, never acted on)"));
    if (!r.apply_methods || !r.apply_methods.length) { c.appendChild(el("p", "No apply method found in the post.", "hint")); return; }
    var t = el("table");
    r.apply_methods.forEach(function (m) {
      var tr = el("tr"); tr.appendChild(el("td", m.type)); tr.appendChild(el("td", m.value));
      var td = el("td"); td.appendChild(pill(m.confidence === "LOW" ? "low confidence" : "high confidence", m.confidence === "LOW" ? "warn" : "ok")); tr.appendChild(td); t.appendChild(tr);
    });
    c.appendChild(t);
    c.appendChild(el("p", "Addresses and links are shown as text. TrustFeed never sends, comments, connects or opens anything for you.", "hint"));
  }

  function renderGaps(r) {
    var c = $("gapsCard"); clear(c); c.appendChild(el("h2", "Skill gaps (never claimed in your email)"));
    if (!r.skill_gaps || !r.skill_gaps.length) { c.appendChild(el("p", "No gaps identified.", "hint")); return; }
    var t = el("table");
    r.skill_gaps.forEach(function (g) { var tr = el("tr"); tr.appendChild(el("td", g.skill)); tr.appendChild(el("td", g.suggestion)); t.appendChild(tr); });
    c.appendChild(t);
  }

  var tip = null;
  function showTip(node, prov) {
    tip = $("tip"); clear(tip);
    if (prov.type === "PROFILE_FACT") {
      tip.appendChild(el("b", "Source: your profile fact " + prov.ref));
      tip.appendChild(el("div", facts[prov.ref] || "(fact text not loaded)", "q"));
    } else {
      tip.appendChild(el("b", "Source: exact quote from the post"));
      tip.appendChild(el("div", "“" + prov.ref + "”", "q"));
    }
    tip.classList.remove("hidden");
    var rc = node.getBoundingClientRect();
    tip.style.left = Math.max(8, Math.min(window.innerWidth - 400, rc.left)) + "px";
    tip.style.top = Math.min(window.innerHeight - 90, rc.bottom + 8) + "px";
    node.classList.add("active");
  }
  function hideTip(node) { $("tip").classList.add("hidden"); if (node) node.classList.remove("active"); }

  function renderDraft(r) {
    var c = $("draftCard"); clear(c); c.appendChild(el("h2", "Draft email (every claim has a receipt)"));
    if (!r.draft) {
      c.appendChild(el("p", r.draft_message || "No verified draft is available for this post.", "hint")); return;
    }
    var src = r.draft_source === "TEMPLATE_FALLBACK" ? "Assembled by the backend from your profile facts and post quotes (the AI's own draft failed verification)" : "Written by the AI and verified by the backend";
    c.appendChild(pill(src, r.draft_source === "TEMPLATE_FALLBACK" ? "warn" : "ok"));
    c.appendChild(el("p", "Subject: " + r.draft.subject, "hint"));
    var d = el("div", null, "draft");
    r.draft.segments.forEach(function (s, i) {
      var span = el("span", s.text + (i < r.draft.segments.length - 1 ? " " : ""), "seg " + (s.kind === "FACTUAL" ? "factual" : "connective"));
      span.dataset.index = String(i);
      if (s.kind === "FACTUAL" && s.provenance) {
        span.tabIndex = 0;
        span.addEventListener("mouseenter", function () { showTip(span, s.provenance); });
        span.addEventListener("mouseleave", function () { hideTip(span); });
        span.addEventListener("focus", function () { showTip(span, s.provenance); });
        span.addEventListener("blur", function () { hideTip(span); });
      }
      d.appendChild(span);
    });
    c.appendChild(d);
    c.appendChild(el("p", "Hover or focus a highlighted sentence to see where it came from. Plain sentences are greetings and sign-offs with no claims. Review and edit before you send anything yourself.", "hint"));
    renderGmailActions(c, r);
  }

  /* ---------------------------------------------------------------- gmail */
  var GMAIL_SCOPES = "https://www.googleapis.com/auth/gmail.compose https://www.googleapis.com/auth/gmail.send";
  function cleanHeader(v) { return String(v || "").replace(/[\r\n]+/g, " ").trim(); }
  function bytesToBase64(bytes) {
    var bin = "";
    for (var i = 0; i < bytes.length; i += 8192) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
    return btoa(bin);
  }
  function toBase64Url(bytes) {
    return bytesToBase64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function encodeUtf8(str) { return new TextEncoder().encode(str); }
  function encodeSubject(str) { return "=?UTF-8?B?" + bytesToBase64(encodeUtf8(cleanHeader(str))) + "?="; }

  function buildRawMime(to, subject, bodyText, file) {
    var headers = ["To: " + cleanHeader(to), "Subject: " + encodeSubject(subject), "MIME-Version: 1.0"];
    if (!file) {
      headers.push("Content-Type: text/plain; charset=UTF-8", "Content-Transfer-Encoding: base64", "", bytesToBase64(encodeUtf8(bodyText)));
      return Promise.resolve(toBase64Url(encodeUtf8(headers.join("\r\n"))));
    }
    return file.arrayBuffer().then(function (buf) {
      var boundary = "tf_" + Math.random().toString(36).slice(2) + "_" + Date.now();
      var fname = cleanHeader(file.name).replace(/"/g, "");
      var ftype = cleanHeader(file.type || "application/octet-stream");
      var parts = [
        "--" + boundary,
        "Content-Type: text/plain; charset=UTF-8",
        "Content-Transfer-Encoding: base64",
        "",
        bytesToBase64(encodeUtf8(bodyText)),
        "--" + boundary,
        'Content-Type: ' + ftype + '; name="' + fname + '"',
        "Content-Transfer-Encoding: base64",
        'Content-Disposition: attachment; filename="' + fname + '"',
        "",
        bytesToBase64(new Uint8Array(buf)),
        "--" + boundary + "--",
        ""
      ];
      headers.push('Content-Type: multipart/mixed; boundary="' + boundary + '"', "", parts.join("\r\n"));
      return toBase64Url(encodeUtf8(headers.join("\r\n")));
    });
  }

  function ensureGmailToken() {
    if (gmailToken) return Promise.resolve(gmailToken);
    if (!CFG.googleClientId) return Promise.reject(new Error("Set googleClientId in frontend/config.js first."));
    if (!window.google || !google.accounts || !google.accounts.oauth2) {
      return Promise.reject(new Error("Google Sign-In script not loaded yet. Check your connection and try again."));
    }
    return new Promise(function (resolve, reject) {
      var client = google.accounts.oauth2.initTokenClient({
        client_id: CFG.googleClientId,
        scope: GMAIL_SCOPES,
        callback: function (resp) {
          if (resp.error || !resp.access_token) reject(new Error(resp.error_description || resp.error || "Gmail permission denied."));
          else { gmailToken = resp.access_token; resolve(gmailToken); }
        }
      });
      client.requestAccessToken({ prompt: "consent" });
    });
  }

  function gmailPost(path, raw) {
    return fetch("https://gmail.googleapis.com/gmail/v1/users/me" + path, {
      method: "POST",
      headers: { "Authorization": "Bearer " + gmailToken, "Content-Type": "application/json" },
      body: JSON.stringify({ raw: raw })
    }).then(function (res) {
      return res.json().then(function (j) {
        if (!res.ok) {
          if (res.status === 401) gmailToken = null;
          throw new Error((j.error && j.error.message) || ("Gmail API error (" + res.status + ")"));
        }
        return j;
      });
    });
  }

  function renderGmailActions(c, r) {
    var emails = (r.apply_methods || []).filter(function (m) { return m.type === "email" && m.value; });
    if (r.draft_status !== "VERIFIED" || r.post_type === "SUSPICIOUS" || !emails.length) return;
    var box = el("div", null, "gmail-box");
    box.appendChild(el("h2", "Gmail actions"));
    var bodyText = r.draft.segments.map(function (s) { return s.text; }).join(" ");

    var toLbl = el("label", "To (verified email from post)");
    var sel = document.createElement("select");
    emails.forEach(function (m) { var opt = el("option", m.value); opt.value = m.value; sel.appendChild(opt); });
    toLbl.appendChild(sel);
    box.appendChild(toLbl);

    var fileLbl = el("label", "Attach resume (optional for Draft, required for Send directly)");
    var fileIn = document.createElement("input");
    fileIn.type = "file";
    fileIn.accept = ".pdf,.doc,.docx";
    fileLbl.appendChild(fileIn);
    box.appendChild(fileLbl);

    var row = el("div", null, "row");
    var connBtn = el("button", gmailToken ? "Gmail connected" : "1. Connect Gmail", "secondary");
    connBtn.disabled = !!gmailToken;
    var draftBtn = el("button", "Create Gmail Draft & Open");
    var sendBtn = el("button", "Send directly (attach resume first)");
    sendBtn.disabled = true;
    var gmsg = el("p", "", "msg");
    var linkWrap = el("div");

    fileIn.addEventListener("change", function () {
      var hasFile = fileIn.files && fileIn.files.length > 0;
      sendBtn.disabled = !hasFile;
      sendBtn.textContent = hasFile ? "Send directly with " + fileIn.files[0].name : "Send directly (attach resume first)";
    });

    connBtn.addEventListener("click", function () {
      gmsg.classList.remove("err"); gmsg.textContent = "Requesting Gmail permission...";
      ensureGmailToken().then(function () {
        connBtn.textContent = "Gmail connected"; connBtn.disabled = true; gmsg.textContent = "Gmail connected (token kept in memory only).";
      }).catch(function (e) { gmsg.textContent = e.message; gmsg.classList.add("err"); });
    });

    function runAction(isSend) {
      var file = fileIn.files && fileIn.files[0];
      if (isSend && !file) { gmsg.textContent = "Attach your resume before sending directly."; gmsg.classList.add("err"); return; }
      draftBtn.disabled = sendBtn.disabled = true;
      gmsg.classList.remove("err"); clear(linkWrap);
      gmsg.textContent = isSend ? "Sending email with resume via Gmail..." : "Creating Gmail draft...";
      ensureGmailToken().then(function () {
        connBtn.textContent = "Gmail connected"; connBtn.disabled = true;
        return buildRawMime(sel.value, r.draft.subject, bodyText, file);
      }).then(function (raw) {
        return gmailPost(isSend ? "/messages/send" : "/drafts", raw);
      }).then(function (resp) {
        if (isSend) {
          gmsg.textContent = "Email sent via Gmail (message id: " + resp.id + ").";
        } else {
          var msgId = resp.message && resp.message.id;
          var url = msgId ? "https://mail.google.com/mail/u/0/#drafts?compose=" + encodeURIComponent(msgId) : "https://mail.google.com/mail/u/0/#drafts";
          gmsg.textContent = "Draft saved in your Gmail.";
          var a = el("a", "Open draft in Gmail", "gmail-link");
          a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer";
          linkWrap.appendChild(a);
          window.open(url, "_blank", "noopener,noreferrer");
        }
      }).catch(function (e) {
        gmsg.textContent = e.message; gmsg.classList.add("err");
      }).finally(function () {
        draftBtn.disabled = false;
        sendBtn.disabled = !(fileIn.files && fileIn.files.length > 0);
      });
    }

    draftBtn.addEventListener("click", function () { runAction(false); });
    sendBtn.addEventListener("click", function () { runAction(true); });

    row.appendChild(connBtn); row.appendChild(draftBtn); row.appendChild(sendBtn);
    box.appendChild(row); box.appendChild(gmsg); box.appendChild(linkWrap);
    c.appendChild(box);
  }

  function renderSave(r) {
    var c = $("saveCard"); clear(c); c.appendChild(el("h2", "Save this application record?"));
    if (!r.save_proposal || !r.proposal_id) { c.appendChild(el("p", "Nothing to save for this post.", "hint")); return; }
    var t = el("table");
    Object.keys(r.save_proposal).forEach(function (k) { var tr = el("tr"); tr.appendChild(el("td", k)); tr.appendChild(el("td", r.save_proposal[k])); t.appendChild(tr); });
    c.appendChild(t);
    var row = el("div", null, "row"), ok = el("button", "Approve and save"), no = el("button", "Reject", "secondary"), msg = el("p", "", "msg");
    ok.addEventListener("click", function () {
      ok.disabled = no.disabled = true; msg.textContent = "Asking the server to approve...";
      if (DEMO) { msg.textContent = "Demo mode: no server call is made."; return; }
      api("POST", "/approve", { proposalId: r.proposal_id }).then(function (res) {
        if (res.status === 200) msg.textContent = "Saved. The server verified owner, expiry and integrity and wrote the record once.";
        else { msg.textContent = "Not saved (" + res.status + "): the server refused. " + (res.status === 410 ? "The proposal expired." : res.status === 409 ? "Already approved or changed." : "Please analyse the post again."); msg.classList.add("err"); }
      }).catch(function () { msg.textContent = "Network error. Nothing was saved."; msg.classList.add("err"); ok.disabled = no.disabled = false; });
    });
    no.addEventListener("click", function () { ok.disabled = no.disabled = true; msg.textContent = "Rejected. Nothing was saved; the proposal expires by itself."; });
    row.appendChild(ok); row.appendChild(no); c.appendChild(row); c.appendChild(msg);
    c.appendChild(el("p", "Saving is enforced by the server: your identity, a 30-minute expiry, an integrity hash and one-time use are all checked there. The agent cannot save anything.", "hint"));
  }

  function render(r) {
    current = r; renderBanner(r); renderSummary(r); renderFlags(r); renderApply(r); renderGaps(r); renderDraft(r); renderSave(r); show("result", true);
    var h = params.get("hover");   // documentation helper: open the provenance tooltip on a given segment
    if (h !== null) { var n = document.querySelector('.seg[data-index="' + h + '"]'); if (n && r.draft) showTip(n, r.draft.segments[Number(h)].provenance); }
  }

  /* ---------------------------------------------------------------- wiring */
  function loadProfileFacts() {
    return api("GET", "/profile").then(function (res) {
      var p = (res.body && res.body.profile) || {};
      ["facts", "education", "interests"].forEach(function (k) { (p[k] || []).forEach(function (f) { if (f.fact_id) facts[f.fact_id] = f.text; }); });
    }).catch(function () { /* tooltips fall back to the fact id */ });
  }

  $("loginBtn").addEventListener("click", function () {
    say("loginMsg", "Signing in...");
    cognitoLogin($("email").value.trim(), $("password").value).then(function (t) {
      token = t; $("password").value = ""; show("login", false); show("work", true); return loadProfileFacts();
    }).catch(function () { say("loginMsg", "Sign-in failed.", true); });
  });

  $("analyzeBtn").addEventListener("click", function () {
    var post = $("post").value, age = $("age").value, body = { post: post };
    if (age !== "") body.posted_minutes_ago = Number(age);
    $("analyzeBtn").disabled = true; say("status", "Analysing... (about 10 seconds: the agent, the verifier and the safety checks all run)"); show("result", false);
    api("POST", "/analyze", body).then(function (res) {
      if (res.status === 200) { say("status", ""); render(res.body); }
      else say("status", (FRIENDLY[res.body && res.body.error] || "The request was refused.") + " (" + res.status + ")", true);
    }).catch(function () { say("status", "Network error.", true); }).finally(function () { $("analyzeBtn").disabled = false; });
  });

  if (DEMO) {
    show("login", false);
    Promise.all([fetch("demo/response.json").then(function (r) { return r.json(); }), fetch("demo/profile.json").then(function (r) { return r.json(); })]).then(function (a) {
      var p = a[1].allowed_fields || a[1];
      ["facts", "education", "interests"].forEach(function (k) { (p[k] || []).forEach(function (f) { if (f.fact_id) facts[f.fact_id] = f.text; }); });
      $("post").value = "(demo) a saved real response is displayed below"; show("work", true); render(a[0]);
    }).catch(function () { say("loginMsg", "Demo files missing.", true); show("login", true); });
  }
})();
