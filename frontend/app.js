/* TrustFeed AI: minimal UI. Security notes (why the code looks the way it does):
 *  - Everything that comes from the server (which contains text influenced by a hostile post) is written with textContent,
 *    never innerHTML, so a post cannot inject markup or script into this page.
 *  - Cognito tokens are scoped to this browser tab in sessionStorage. Passwords are never stored.
 *  - Only explicit clicks open HTTP(S) application links found in post evidence (R6).
 *  - A browser button is not a security boundary: "Approve" only sends the proposalId; the server re-checks owner, expiry,
 *    integrity and one-time use (see backend/approval/approve_handler.py).
 *  - ?demo=1 renders a REAL saved API response from frontend/demo/ (used for documentation screenshots); it never calls AWS.
 */
(function () {
  "use strict";
  var CFG = window.TRUSTFEED || {};
  var params = new URLSearchParams(location.search);
  var DEMO = params.get("demo") === "1";
  var token = null;
  var sessionKey = "trustfeed-session:" + CFG.clientId;
  var activeSession = null;
  var sessionEpoch = 0;
  var renewal = null;
  var firstPasswordChallenge = null;
  var facts = {};            // fact_id -> {text}, from GET /profile
  var current = null;        // last analyze response
  var unmountDraftEditor;
  var resumeSaving = false;
  var resumeFactIds = [];
  var resumePdfImport = 0;
  // Match backend/api/intake.py. Count Unicode code points and the serialized request's UTF-8 bytes.
  var MAX_POST_CHARS = 8000;
  var MAX_BODY_BYTES = 16 * 1024;
  var encoder = new TextEncoder();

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
  function cognitoRequest(operation, payload) {
    return fetch("https://cognito-idp." + CFG.region + ".amazonaws.com/", {
      method: "POST",
      headers: { "Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": "AWSCognitoIdentityProviderService." + operation },
      body: JSON.stringify(payload)
    }).then(async function (r) {
      var body = await r.text();
      var result = body ? JSON.parse(body) : {};
      if (!r.ok) {
        var error = new Error("Cognito request failed");
        error.code = String(result.__type || "").split("#").pop();
        throw error;
      }
      return result;
    });
  }
  async function api(method, path, body) {
    var epoch = sessionEpoch;
    function send(idToken) {
      if (epoch !== sessionEpoch) throw new Error("Session changed");
      return fetch(CFG.apiUrl + path, {
        method: method,
        headers: { "Content-Type": "application/json", "Authorization": idToken },
        body: body ? JSON.stringify(body) : undefined
      });
    }
    var requestToken = await usableToken();
    var response = await send(requestToken);
    if (epoch !== sessionEpoch) throw new Error("Session changed");
    if (response.status === 401) response = await send(await usableToken(requestToken));
    var responseText = await response.text();
    if (epoch !== sessionEpoch) throw new Error("Session changed");
    if (response.status === 401) endSession("Your session expired. Sign in again.");
    var result = {};
    try { result = JSON.parse(responseText); } catch (e) { /* non-JSON */ }
    return { status: response.status, body: result };
  }

  function usableToken(rejectedToken) {
    if (activeSession && activeSession.expiresAt > Date.now() + 30000 && token !== rejectedToken) {
      return Promise.resolve(token);
    }
    if (renewal) return renewal.promise;
    var refreshToken = activeSession && activeSession.refreshToken;
    if (!refreshToken) {
      endSession("Your session expired. Sign in again.");
      return Promise.reject(new Error("No refresh token"));
    }
    var epoch = sessionEpoch;
    var attempt = {};
    renewal = attempt;
    attempt.promise = cognitoRequest("InitiateAuth", {
      AuthFlow: "REFRESH_TOKEN_AUTH", ClientId: CFG.clientId,
      AuthParameters: { REFRESH_TOKEN: refreshToken }
    }).then(function (result) {
      if (epoch !== sessionEpoch) throw new Error("Session changed");
      if (!saveSession(sessionFromAuth(result.AuthenticationResult, refreshToken))) {
        throw new Error("No usable refreshed session");
      }
      return token;
    }).catch(function (error) {
      if (epoch === sessionEpoch && ["NotAuthorizedException", "UserNotFoundException", "UserNotConfirmedException"].includes(error.code)) {
        endSession("Your session expired. Sign in again.");
      }
      throw error;
    }).finally(function () {
      if (renewal === attempt) renewal = null;
    });
    return attempt.promise;
  }
  var FRIENDLY = {
    unexpected_field: "The request contained a field the server does not accept.", post_must_be_a_string: "The post must be plain text.",
    post_too_long: "The post is longer than 8,000 characters.", post_too_short: "The post needs at least 20 characters.",
    body_too_large: "The request exceeds 16 KB. Shorten the post or replace decorative characters with plain text.",
    target_role_invalid: "Enter a role heading between 8 and 120 characters.",
    target_role_not_in_post: "Copy the role heading from its own line in the post.",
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
    if (r.score && r.score.reason === "PROFILE_FACTS_REQUIRED") {
      c.appendChild(pill("Profile needed", "muted"));
      c.appendChild(el("p", "Add skills, education or experience in My resume facts, then analyse the post again for a personal fit estimate.", "hint"));
    } else if (!r.score || r.score.status !== "SCORED") {
      c.appendChild(el("p", "No fit score for this post.", "hint"));
    }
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
    if (!r.security_flags || !r.security_flags.length) {
      c.appendChild(pill("No red flags detected in the pasted text", "muted"));
      c.appendChild(el("p", "The employer and links remain unverified.", "hint"));
      return;
    }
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
      var tr = el("tr"); tr.appendChild(el("td", m.type));
      var address = el("td", m.value, "apply-address");
      if (String(m.type).toLowerCase() === "link" && typeof m.value === "string" &&
          typeof m.evidence_quote === "string" && m.evidence_quote.includes(m.value) &&
          /^https?:\/\//i.test(m.value) && !/[\s\\\u0000-\u001f\u007f]/.test(m.value)) {
        var url = null;
        try { url = new URL(m.value); } catch (e) { /* keep invalid URLs as text */ }
        if (url && url.hostname && !url.username && !url.password) {
          clear(address);
          var link = el("a", m.value);
          link.href = url.href;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          address.appendChild(link);
          var host = url.hostname.replace(/\.$/, "");
          var note = host === "lnkd.in" ? " · Shortened link. Final destination unknown." : "";
          address.appendChild(el("div", "Visible hostname: " + url.hostname + note, "hint"));
        }
      }
      tr.appendChild(address);
      var td = el("td"); td.appendChild(pill(m.confidence === "LOW" ? "low confidence" : "high confidence", m.confidence === "LOW" ? "warn" : "ok")); tr.appendChild(td); t.appendChild(tr);
    });
    c.appendChild(t);
    c.appendChild(el("p", "Application links open in a new tab when clicked. The visible hostname does not verify the destination.", "hint"));
  }

  function renderGaps(r) {
    var c = $("gapsCard"); clear(c); c.appendChild(el("h2", "Skill gaps (never claimed in your email)"));
    if (r.score && r.score.reason === "PROFILE_FACTS_REQUIRED") {
      c.appendChild(el("p", "Add profile facts to compare your skills with the job requirements.", "hint"));
      return;
    }
    if (!r.skill_gaps || !r.skill_gaps.length) { c.appendChild(el("p", "No gaps identified from the available profile facts.", "hint")); return; }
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

  function disposeDraftEditor() {
    if (unmountDraftEditor) unmountDraftEditor();
    unmountDraftEditor = null;
  }

  function renderDraft(r) {
    disposeDraftEditor();
    var c = $("draftCard"); clear(c); c.appendChild(el("h2", "Draft email (every claim has a receipt)"));
    if (!r.draft) {
      c.appendChild(el("p", r.draft_message || "No verified draft is available for this post.", "hint")); return;
    }
    var src = r.draft_source === "TEMPLATE_FALLBACK" ? "Assembled by the backend from your profile facts and post quotes (the AI's own draft failed verification)" : "Written by the AI and verified by the backend";
    c.appendChild(pill(src, r.draft_source === "TEMPLATE_FALLBACK" ? "warn" : "ok"));
    c.appendChild(el("p", "Subject: " + r.draft.subject, "hint"));
    var d = el("div", null, "draft");
    r.draft.segments.forEach(function (s, i) {
      var span = el("span", s.text, "seg " + (s.kind === "FACTUAL" ? "factual" : "connective"));
      span.dataset.index = String(i);
      if (s.kind === "FACTUAL" && s.provenance) {
        span.tabIndex = 0;
        span.addEventListener("mouseenter", function () { showTip(span, s.provenance); });
        span.addEventListener("mouseleave", function () { hideTip(span); });
        span.addEventListener("focus", function () { showTip(span, s.provenance); });
        span.addEventListener("blur", function () { hideTip(span); });
      }
      d.appendChild(span);
      if (i < r.draft.segments.length - 1) d.appendChild(document.createElement("br"));
      if (i < r.draft.segments.length - 1) d.appendChild(document.createElement("br"));
    });
    c.appendChild(d);
    c.appendChild(el("p", "Hover or focus a highlighted sentence to see where it came from. Plain sentences are greetings and sign-offs with no claims. Review and edit before you send anything yourself.", "hint"));

    var editor = el("div");
    c.appendChild(editor);
    import("./dist/draft-editor-v2.mjs").then(function (module) {
      if (current === r && editor.isConnected) unmountDraftEditor = module.mountDraftEditor(editor, r.draft);
    }).catch(function () {
      if (current === r && editor.isConnected) editor.textContent = "Editor unavailable. You can copy the original draft above.";
    });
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
      if (res.status !== 200 || !res.body.profile) return;
      var p = res.body.profile;
      ["facts", "education", "interests"].forEach(function (k) { (p[k] || []).forEach(function (f) { if (f.fact_id) facts[f.fact_id] = f.text; }); });
      setResumeFacts(p.resume_facts || []);
      show("resumeProfile", true);
    }).catch(function () { /* tooltips fall back to the fact id */ });
  }

  function setResumeFacts(entries) {
    resumeFactIds.forEach(function (id) { delete facts[id]; });
    resumeFactIds = entries.map(function (entry) {
      facts[entry.fact_id] = entry.text;
      return entry.fact_id;
    });
    $("resumeFacts").value = entries.map(function (entry) { return entry.text; }).join("\n");
  }

  function clearPdfPreview() {
    resumePdfImport++;
    $("resumePdf").value = "";
    $("resumePdfText").value = "";
    show("resumePreview", false);
    say("resumePdfMsg", "");
  }

  $("clearPdfPreview").addEventListener("click", clearPdfPreview);
  $("resumePdf").addEventListener("change", async function () {
    var file = this.files[0];
    clearPdfPreview();
    if (!file || !token) return;
    var importId = resumePdfImport;
    say("resumePdfMsg", "Reading the PDF in this browser…");
    var pdfImport;
    try {
      pdfImport = await import("./pdf-import.mjs");
      if (importId !== resumePdfImport) return;
      var extracted = await pdfImport.extractResumeText(file);
      if (importId !== resumePdfImport) return;
      $("resumePdfText").value = extracted;
      show("resumePreview", true);
      say("resumePdfMsg", "Select the text you want to add, then review it before saving.");
    } catch (error) {
      if (importId !== resumePdfImport) return;
      var message = pdfImport && error instanceof pdfImport.ResumePdfError ? error.message :
        error.name === "PasswordException" ? "This PDF is password-protected. Choose an unlocked copy." :
        "Could not read this PDF. Try another file or paste resume facts directly.";
      say("resumePdfMsg", message, true);
    }
  });

  $("addPdfSelection").addEventListener("click", function () {
    if (!token || resumeSaving) return;
    var preview = $("resumePdfText");
    var selected = preview.value.slice(preview.selectionStart, preview.selectionEnd).trim();
    if (!selected) {
      say("resumePdfMsg", "Select some text in the preview first.", true);
      preview.focus();
      return;
    }
    var factsEditor = $("resumeFacts");
    factsEditor.value = [factsEditor.value.trim(), selected].filter(Boolean).join("\n");
    factsEditor.focus();
    say("resumeMsg", "Review the copied text and keep one fact per line before saving.");
  });

  $("resumeFactsForm").addEventListener("submit", async function (event) {
    event.preventDefault();
    if (resumeSaving || !token) return;
    if ($("analyzeBtn").disabled) {
      say("resumeMsg", "Wait for the current analysis to finish before saving.", true);
      return;
    }
    var ownerSession = sessionEpoch;
    var entries = $("resumeFacts").value.split(/\r?\n/).map(function (line) { return line.trim(); }).filter(Boolean);
    if (entries.length > 12 || entries.some(function (line) {
      var length = Array.from(line).length;
      return length < 8 || length > 300;
    })) {
      say("resumeMsg", "Use up to 12 facts with 8–300 characters per line.", true);
      return;
    }
    resumeSaving = true;
    $("saveResumeFacts").disabled = true;
    $("resumeFacts").readOnly = true;
    say("resumeMsg", "Saving…");
    try {
      var res = await api("POST", "/profile/resume-facts", {facts: entries});
      if (ownerSession !== sessionEpoch) return;
      if (res.status === 200) {
        setResumeFacts(res.body.resume_facts);
        current = null;
        disposeDraftEditor();
        show("result", false);
        hideTip();
        say("resumeMsg", entries.length ? "Saved. Analyse a job post to use these facts in a new draft." : "Resume facts removed.");
      } else {
        var message = res.body.error === "sensitive_resume_fact" ?
          "Remove any sensitive information or angle brackets and try again." : "Could not save resume facts.";
        say("resumeMsg", message, true);
      }
    } catch (error) {
      if (ownerSession === sessionEpoch) say("resumeMsg", "Could not save resume facts. Try again.", true);
    } finally {
      resumeSaving = false;
      $("saveResumeFacts").disabled = false;
      $("resumeFacts").readOnly = false;
    }
  });

  function endSession(message) {
    sessionEpoch++;
    activeSession = null;
    renewal = null;
    token = null;
    facts = {};
    current = null;
    disposeDraftEditor();
    show("resumeProfile", false);
    $("resumeProfile").open = false;
    clearPdfPreview();
    setResumeFacts([]);
    say("resumeMsg", "");
    show("manageUsers", false);
    $("manageUsers").open = false;
    $("inviteUserForm").reset();
    $("manageRoleForm").reset();
    say("adminMsg", "");
    try { sessionStorage.removeItem(sessionKey); } catch (e) { /* storage may be disabled */ }
    show("work", false);
    show("result", false);
    ["banner", "summaryCard", "flagsCard", "applyCard", "gapsCard", "draftCard", "saveCard"].forEach(function (id) { clear($(id)); });
    hideTip();
    clear($("tip"));
    $("post").value = "";
    $("age").value = "";
    $("targetRole").value = "";
    refreshPostLimits();
    say("status", "");
    show("login", true);
    say("loginMsg", message);
  }

  function sessionFromAuth(auth, previousRefreshToken) {
    if (!auth) return null;
    return { idToken: auth.IdToken, refreshToken: auth.RefreshToken || previousRefreshToken || null,
      expiresAt: Date.now() + auth.ExpiresIn * 1000 };
  }

  function saveSession(session) {
    if (!session || typeof session.idToken !== "string" || !session.idToken ||
        !Number.isFinite(session.expiresAt)) return false;
    activeSession = session;
    token = session.idToken;
    try { sessionStorage.setItem(sessionKey, JSON.stringify(session)); } catch (e) { /* sign-in still works in memory */ }
    return true;
  }

  function showSignedIn() {
    show("login", false);
    show("work", true);
    loadProfileFacts();
    api("GET", "/admin/access").then(function (res) {
      show("manageUsers", res.status === 200 && res.body.admin === true);
    }).catch(function () { /* user management stays hidden */ });
  }

  $("signOutBtn").addEventListener("click", function () {
    var refreshToken = activeSession && activeSession.refreshToken;
    endSession("Signed out.");
    if (refreshToken) {
      cognitoRequest("RevokeToken", { ClientId: CFG.clientId, Token: refreshToken }).catch(function () {
        /* The tab session is already cleared. */
      });
    }
  });

  $("loginBtn").addEventListener("click", function () {
    var email = $("email").value.trim();
    $("loginBtn").disabled = true;
    say("loginMsg", "Signing in...");
    cognitoRequest("InitiateAuth", {AuthFlow: "USER_PASSWORD_AUTH", ClientId: CFG.clientId,
      AuthParameters: {USERNAME: email, PASSWORD: $("password").value}}).then(function (result) {
      $("password").value = "";
      if (result.ChallengeName === "NEW_PASSWORD_REQUIRED" && result.Session) {
        var params = result.ChallengeParameters || {};
        firstPasswordChallenge = {session: result.Session, username: params.USERNAME || params.USER_ID_FOR_SRP || email};
        show("firstPasswordForm", true);
        $("newPassword").focus();
        say("loginMsg", "Set a new password to finish signing in.");
        return;
      }
      finishLogin(result);
    }).catch(function () { say("loginMsg", "Sign-in failed.", true); })
      .finally(function () { $("loginBtn").disabled = !!firstPasswordChallenge; });
  });

  function finishLogin(result) {
    if (!saveSession(sessionFromAuth(result.AuthenticationResult))) {
      throw new Error("No usable sign-in session");
    }
    sessionEpoch++;
    renewal = null;
    closePasswordForm();
    showSignedIn();
  }

  function closePasswordForm() {
    firstPasswordChallenge = null;
    $("newPassword").value = "";
    $("loginBtn").disabled = false;
    show("firstPasswordForm", false);
    say("loginMsg", "");
  }

  $("cancelPasswordBtn").addEventListener("click", closePasswordForm);
  $("firstPasswordForm").addEventListener("submit", async function (event) {
    event.preventDefault();
    var challenge = firstPasswordChallenge;
    if (!challenge) return;
    var submit = event.currentTarget.querySelector('button[type="submit"]');
    submit.disabled = true;
    try {
      var result = await cognitoRequest("RespondToAuthChallenge", {
        ClientId: CFG.clientId, ChallengeName: "NEW_PASSWORD_REQUIRED", Session: challenge.session,
        ChallengeResponses: {USERNAME: challenge.username, NEW_PASSWORD: $("newPassword").value}
      });
      if (challenge === firstPasswordChallenge) finishLogin(result);
    } catch (error) {
      if (challenge === firstPasswordChallenge) {
        closePasswordForm();
        say("loginMsg", "Could not set the password. Sign in with the temporary password and try again.", true);
      }
    } finally {
      submit.disabled = false;
    }
  });

  var ADMIN_ERRORS = {
    admin_access_required: "Your account does not have admin access.",
    account_already_exists: "This account already exists.",
    account_not_found: "No account matches that email.",
    cannot_revoke_own_access: "You cannot revoke your own admin access.",
    user_must_complete_sign_in: "This user must complete their first sign-in before becoming an admin.",
    invalid_email: "Enter a valid email address.",
    invalid_name: "Enter a valid display name.",
    user_management_unavailable: "User management is temporarily unavailable."
  };

  function manageUser(form, payload, message) {
    var button = form.querySelector('button[type="submit"]');
    button.disabled = true;
    say("adminMsg", "Working…");
    api("POST", "/admin/users", payload).then(function (res) {
      if (res.status === 200 || res.status === 201) {
        form.reset();
        say("adminMsg", message);
      } else {
        say("adminMsg", ADMIN_ERRORS[res.body.error] || "Could not complete the request.", true);
      }
    }).catch(function () { say("adminMsg", "Could not complete the request.", true); })
      .finally(function () { button.disabled = false; });
  }

  $("inviteUserForm").addEventListener("submit", function (event) {
    event.preventDefault();
    manageUser(event.currentTarget, {action: "invite", email: $("inviteEmail").value.trim(), name: $("inviteName").value.trim()},
      "Invitation requested. The user can sign in with the temporary password in their email.");
  });

  $("manageRoleForm").addEventListener("submit", function (event) {
    event.preventDefault();
    manageUser(event.currentTarget, {action: $("roleAction").value, email: $("roleEmail").value.trim()}, "Admin access updated.");
  });

  function analysisBody() {
    var age = $("age").value, body = { post: $("post").value };
    if (age !== "") body.posted_minutes_ago = Number(age);
    var role = $("targetRole").value.trim();
    if (role) body.target_role = role;
    return body;
  }

  function updatePostLimits(body) {
    var chars = Array.from(body.post).length;
    var bytes = encoder.encode(JSON.stringify(body)).length;
    var error = chars > MAX_POST_CHARS ? FRIENDLY.post_too_long :
      bytes > MAX_BODY_BYTES ? FRIENDLY.body_too_large : "";
    var counts = chars.toLocaleString("en-US") + " / 8,000 characters · " +
      bytes.toLocaleString("en-US") + " / 16,384 request bytes";
    say("postLimits", counts + (error ? " · " + error : ""), !!error);
    $("post").setAttribute("aria-invalid", String(!!error));
    return error;
  }

  function refreshPostLimits() { updatePostLimits(analysisBody()); }
  $("post").addEventListener("input", refreshPostLimits);
  $("age").addEventListener("input", refreshPostLimits);
  $("targetRole").addEventListener("input", refreshPostLimits);
  refreshPostLimits();

  $("analyzeBtn").addEventListener("click", function () {
    if (resumeSaving) { say("status", "Wait for your resume facts to finish saving.", true); return; }
    var body = analysisBody(), error = updatePostLimits(body);
    if (error) { say("status", error, true); return; }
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
      $("post").value = "(demo) a saved real response is displayed below";
      refreshPostLimits();
      show("work", true); render(a[0]);
    }).catch(function () { say("loginMsg", "Demo files missing.", true); show("login", true); });
  } else restoreSession();

  async function restoreSession() {
    var saved;
    try { saved = JSON.parse(sessionStorage.getItem(sessionKey)); } catch (e) { return; }
    if (!saved || !saveSession(saved)) return;
    var epoch = sessionEpoch;
    $("loginBtn").disabled = true;
    try {
      await usableToken();
      if (epoch === sessionEpoch) showSignedIn();
    } catch (error) {
      if (epoch === sessionEpoch) say("loginMsg", "Could not restore sign-in. Reload to retry or sign in again.", true);
    } finally {
      $("loginBtn").disabled = false;
    }
  }
})();
