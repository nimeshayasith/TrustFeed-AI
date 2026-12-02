const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const vm = require("node:vm");

const key = "trustfeed-session:test";
const source = readFileSync(join(__dirname, "app.js"), "utf8");

function launch(saved, respond) {
  const state = { storage: new Map([[key, JSON.stringify(saved)]]), requests: [], elements: new Map() };
  function element(id) {
    if (!state.elements.has(id)) {
      state.elements.set(id, {
        value: "", hidden: true, disabled: false,
        classList: {
          toggle(name, on) { if (name === "hidden") element(id).hidden = on; },
          add() {},
        },
        addEventListener(name, callback) { this[name] = callback; },
        setAttribute() {},
        reset() {},
      });
    }
    return state.elements.get(id);
  }
  vm.runInNewContext(source, {
    window: { TRUSTFEED: { clientId: "test", region: "ap-south-1", apiUrl: "https://api.example" } },
    location: { search: "" }, URLSearchParams, TextEncoder,
    document: { getElementById: element },
    sessionStorage: {
      getItem: (name) => state.storage.get(name),
      setItem: (name, value) => state.storage.set(name, value),
      removeItem: (name) => state.storage.delete(name),
    },
    fetch(url, options) {
      const request = { url, options };
      state.requests.push(request);
      return Promise.resolve(respond(request));
    },
  });
  return { ...state, element };
}

const response = (status, body = {}) => ({ ok: status < 400, status, text: async () => JSON.stringify(body) });
const updatedToken = response(200, { AuthenticationResult: { IdToken: "renewed", ExpiresIn: 3600 } });
const settle = () => new Promise(setImmediate);

test("renewal restores an expired tab session without credentials", async () => {
  const app = launch({ idToken: "expired", refreshToken: "refresh", expiresAt: 0 }, ({ url }) =>
    url.startsWith("https://cognito-") ? updatedToken : response(200));
  await settle();
  assert.equal(app.element("work").hidden, false);
  assert.equal(JSON.parse(app.storage.get(key)).idToken, "renewed");
  assert.equal(JSON.parse(app.storage.get(key)).refreshToken, "refresh");
  assert.deepEqual(JSON.parse(app.requests[0].options.body), {
    AuthFlow: "REFRESH_TOKEN_AUTH", ClientId: "test", AuthParameters: { REFRESH_TOKEN: "refresh" },
  });
  assert(app.requests.slice(1).every(({ options }) => options.headers.Authorization === "renewed"));
});

test("parallel API 401s share renewal and each retry once", async () => {
  const app = launch({ idToken: "rejected", refreshToken: "refresh", expiresAt: Date.now() + 3600000 },
    ({ url, options }) => url.startsWith("https://cognito-") ? updatedToken :
      response(options.headers.Authorization === "rejected" ? 401 : 200));
  await settle();
  assert.equal(app.requests.filter(({ url }) => url.startsWith("https://cognito-")).length, 1);
  assert.equal(app.requests.filter(({ options }) => options.headers.Authorization === "renewed").length, 2);
  assert.equal(app.element("work").hidden, false);
});

test("invalid refresh token clears the session", async () => {
  const app = launch({ idToken: "expired", refreshToken: "revoked", expiresAt: 0 },
    () => response(400, { __type: "NotAuthorizedException" }));
  await settle();
  assert.equal(app.storage.has(key), false);
  assert.equal(app.element("login").hidden, false);
  assert.match(app.element("loginMsg").textContent, /expired/);
  assert.equal(app.requests.length, 1);
});
