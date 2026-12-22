/* FCB Digital Campus: passkeys (WebAuthn) in the browser.
 *
 * Loaded only on the pages that use passkeys: the sign-in page, the two-step code page, My account and Add a passkey.
 * Nothing here is needed to sign in. Every passkey button and form starts hidden and is shown only after this script has checked
 * that the browser can really use passkeys (feature detection, never a browser name). Without JavaScript, or in an old browser, the
 * pages work exactly as before with the password and the six-digit code.
 *
 * What it looks for in the page (all plain data attributes, so the content security policy needs nothing special):
 *   [data-passkey-root]      a block with data-options-url, data-verify-url, data-csrf and optionally data-next, data-instead, data-origin
 *     [data-passkey-button]  a button that signs in (the root also has data-passkey-signin or data-passkey-two-step)
 *     [data-passkey-form]    the "name it and add it" form (the root also has data-passkey-register)
 *     [data-passkey-status]  where a plain sentence is shown when something does not work
 *   [data-passkey-add]          the "Add a passkey" link on My account
 *   [data-passkey-unsupported]  the quiet line "This browser cannot use passkeys..."
 *   [data-passkey-has-platform] / [data-passkey-no-platform]  hints for this device, shown after an extra check
 *
 * Plain ES5 plus Promise and fetch (both exist in every browser that has WebAuthn), so it runs in Safari on a Mac and on an iPhone.
 * The server never trusts anything done here: it checks the answer again (core/passkeys.py).
 */
(function () {
  "use strict";

  var supported = !!(window.PublicKeyCredential && window.Promise && window.fetch && navigator.credentials &&
    typeof navigator.credentials.create === "function" && typeof navigator.credentials.get === "function");

  /* ---------- base64url <-> bytes ---------- */
  function toBuffer(text) {
    var padded = text + "===".slice((text.length + 3) % 4);
    var raw = atob(padded.replace(/-/g, "+").replace(/_/g, "/"));
    var bytes = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return bytes.buffer;
  }
  function toText(buffer) {
    var bytes = new Uint8Array(buffer), raw = "";
    for (var i = 0; i < bytes.length; i++) raw += String.fromCharCode(bytes[i]);
    return btoa(raw).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  /* ---------- the server's JSON <-> what the browser wants ---------- */
  function creationOptions(json) {
    json.challenge = toBuffer(json.challenge);
    json.user.id = toBuffer(json.user.id);
    (json.excludeCredentials || []).forEach(function (item) { item.id = toBuffer(item.id); });
    return json;
  }
  function requestOptions(json) {
    json.challenge = toBuffer(json.challenge);
    (json.allowCredentials || []).forEach(function (item) { item.id = toBuffer(item.id); });
    return json;
  }
  function attestationJSON(cred) {
    var response = cred.response;
    return {
      id: cred.id, rawId: toText(cred.rawId), type: cred.type, authenticatorAttachment: cred.authenticatorAttachment || undefined,
      response: {
        clientDataJSON: toText(response.clientDataJSON), attestationObject: toText(response.attestationObject),
        transports: typeof response.getTransports === "function" ? response.getTransports() : [],
      },
    };
  }
  function assertionJSON(cred) {
    var response = cred.response;
    return {
      id: cred.id, rawId: toText(cred.rawId), type: cred.type, authenticatorAttachment: cred.authenticatorAttachment || undefined,
      response: {
        clientDataJSON: toText(response.clientDataJSON), authenticatorData: toText(response.authenticatorData),
        signature: toText(response.signature), userHandle: response.userHandle ? toText(response.userHandle) : null,
      },
    };
  }

  /* ---------- talking to the server ---------- */
  function post(url, csrf, body) {
    return fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "Accept": "application/json", "X-CSRFToken": csrf },
      body: JSON.stringify(body || {}),
    }).then(function (response) {
      return response.json().then(function (data) { return data; }, function () { return { ok: false, message: "" }; });
    });
  }
  function go(path) {
    if (typeof path === "string" && path.charAt(0) === "/" && path.charAt(1) !== "/") window.location.assign(path);
  }

  /* ---------- plain messages ---------- */
  function attr(root, name) { return root.getAttribute(name) || ""; }
  function sentence(error, root) {
    var instead = attr(root, "data-instead") || "You can sign in with your email and password instead.";
    var name = error && error.name;
    if (error && error.serverMessage) return error.serverMessage;
    if (name === "NotAllowedError" || name === "AbortError") return "That was cancelled or timed out. Nothing was changed. " + instead;
    if (name === "InvalidStateError") return "This device or key already has a passkey for your account. Nothing was changed.";
    if (name === "SecurityError") {
      var origin = attr(root, "data-origin");
      return "Passkeys cannot be used at this address." + (origin ? " Open the site at " + origin + " and try again." : "") + " " + instead;
    }
    if (name === "NotSupportedError") return "This device or key cannot make a passkey. " + instead;
    return "That did not work. Nothing was changed. " + instead;
  }
  function show(root, text) {
    var box = root.querySelector("[data-passkey-status]");
    if (!box) return;
    box.textContent = text;
    box.hidden = false;
  }
  function clear(root) {
    var box = root.querySelector("[data-passkey-status]");
    if (box) { box.textContent = ""; box.hidden = true; }
  }
  function busy(root, on) {
    var controls = root.querySelectorAll("[data-passkey-button], [data-passkey-form] button");
    for (var i = 0; i < controls.length; i++) {
      if (on) controls[i].setAttribute("disabled", "disabled"); else controls[i].removeAttribute("disabled");
    }
  }
  function refuse(result) {
    var error = new Error("refused");
    error.serverMessage = result.message || "";
    error.redirectTo = result.redirect || "";
    throw error;
  }
  function fail(root, error) {
    busy(root, false);
    if (error && error.redirectTo && !error.serverMessage) { go(error.redirectTo); return; }
    show(root, sentence(error, root));
    if (error && error.redirectTo) window.setTimeout(function () { go(error.redirectTo); }, 2500);
    var fields = document.querySelectorAll("input[name=code], input[name=username], input[name=password]");
    for (var i = 0; i < fields.length; i++) {
      if (!fields[i].value && fields[i].offsetParent !== null) { try { fields[i].focus(); } catch (e) { /* not focusable */ } break; }
    }
  }

  /* ---------- the three things a person can do ---------- */
  function signIn(root) {
    var csrf = attr(root, "data-csrf"), next = attr(root, "data-next");
    clear(root); busy(root, true);
    post(attr(root, "data-options-url"), csrf).then(function (result) {
      if (!result.ok) refuse(result);
      return navigator.credentials.get({ publicKey: requestOptions(result.options) });
    }).then(function (cred) {
      if (!cred) throw new Error("no credential");
      return post(attr(root, "data-verify-url") + (next ? "?next=" + encodeURIComponent(next) : ""), csrf, { credential: assertionJSON(cred) });
    }).then(function (result) {
      if (!result.ok) refuse(result);
      go(result.redirect);
    }).catch(function (error) { fail(root, error); });
  }

  function register(root, form) {
    var csrf = attr(root, "data-csrf"), field = form.querySelector("input[name=name]");
    clear(root); busy(root, true);
    post(attr(root, "data-options-url"), csrf, { name: field ? field.value : "" }).then(function (result) {
      if (!result.ok) refuse(result);
      return navigator.credentials.create({ publicKey: creationOptions(result.options) });
    }).then(function (cred) {
      if (!cred) throw new Error("no credential");
      return post(attr(root, "data-verify-url"), csrf, { credential: attestationJSON(cred) });
    }).then(function (result) {
      if (!result.ok) refuse(result);
      go(result.redirect);
    }).catch(function (error) { fail(root, error); });
  }

  /* ---------- show what the browser can do ---------- */
  function reveal(selector, on) {
    var items = document.querySelectorAll(selector);
    for (var i = 0; i < items.length; i++) items[i].hidden = !on;
  }

  function start() {
    reveal("[data-passkey-unsupported]", !supported);
    if (!supported) return;
    var roots = document.querySelectorAll("[data-passkey-root]");
    for (var i = 0; i < roots.length; i++) {
      (function (root) {
        root.hidden = false;
        var button = root.querySelector("[data-passkey-button]"), form = root.querySelector("[data-passkey-form]");
        if (button) {
          button.hidden = false;
          button.addEventListener("click", function () { signIn(root); });
        }
        if (form) {
          form.hidden = false;
          form.addEventListener("submit", function (event) { event.preventDefault(); register(root, form); });
        }
      })(roots[i]);
    }
    reveal("[data-passkey-add]", true);
    if (typeof PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable === "function") {
      PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable().then(function (available) {
        reveal("[data-passkey-has-platform]", available);
        reveal("[data-passkey-no-platform]", !available);
      }, function () { reveal("[data-passkey-no-platform]", true); });
    } else {
      reveal("[data-passkey-no-platform]", true);
    }
  }

  start();
})();
