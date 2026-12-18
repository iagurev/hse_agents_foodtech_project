const el = (selector) => document.querySelector(selector);
const pause = () => new Promise((resolve) => setTimeout(resolve, 50));
async function wait(condition, label) {
  for (let i = 0; i < 100; i++) {
    if (condition()) return;
    await pause();
  }
  throw new Error("Timeout: " + label);
}
const visible = (selector) =>
  wait(() => el(selector)?.getClientRects().length, selector);
const click = async (selector) => {
  await visible(selector);
  el(selector).click();
  await pause();
};
function input(selector, value) {
  const field = el(selector);
  Object.getOwnPropertyDescriptor(
    Object.getPrototypeOf(field),
    "value",
  ).set.call(field, value);
  field.dispatchEvent(
    new Event(field.tagName === "SELECT" ? "change" : "input", {
      bubbles: true,
    }),
  );
}

await click(".page-content button.secondary");
await visible(".auth-form");
const ios = location.protocol === "kstolu:";
const login = (ios ? "WebKit-" : "Android-") + crypto.randomUUID();
function credentials() {
  input("[autocomplete=username]", login);
  input(".password-field input", "test-🫑");
}
credentials();
await click(".auth-form .primary");
await visible("select[name=goal]");
for (const [field, value] of Object.entries({
  goal: "ideas",
  sex: "male",
  age: 24,
  height: 180,
  weight: 72,
})) {
  input("[name=" + field + "]", value);
}
await click(".profile-form .primary");
await click(".questionnaire-intro button");
await visible(".composer textarea");
if (document.cookie.includes("meal_session"))
  throw new Error("Cookie visible to JavaScript");
if ((await fetch("/api/me")).status !== 200) throw new Error("Session missing");
if (
  ios && await fetch("/api/test/redirect").then(
    () => true,
    () => false,
  )
)
  throw new Error("Followed redirect");
await document.fonts.ready;
if (
  ![...document.fonts].some(
    (font) => font.family.includes("Manrope") && font.status === "loaded",
  )
) {
  throw new Error("Missing local Manrope");
}
async function send() {
  input(".composer textarea", "Составь меню");
  await click(".composer button.send");
  await wait(
    () => el(".send.stop") && document.body.innerText.includes("Ответ"),
    "live SSE delta",
  );
}
await send();
await click(".send.stop");
await wait(() => !el(".send.stop"), "stop");
await send();
await fetch("/api/test/finish");
await wait(() => !el(".send.stop"), "final SSE event");

location.hash = "/inventory?from=%2Fcarts";
await click(".photo-start");
const canvas = document.createElement("canvas");
const jpeg = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg"));
const files = new DataTransfer();
for (const name of ["first.jpg", "second.jpg"])
  files.items.add(new File([jpeg], name, {type: "image/jpeg"}));
const gallery = el(".photo-flow input[multiple]");
gallery.files = files.files;
gallery.dispatchEvent(new Event("change", { bubbles: true }));
await wait(() => document.querySelectorAll(".photo-thumb img").length === 2 &&
  el(".photo-thumb img").naturalWidth > 0, "inventory previews");
await click(".photo-flow .primary");
await wait(() => el(".photo-item input")?.value === "500", "summed photos");
input(".photo-item input", "600");
await click(".photo-flow .primary");
await wait(() => el(".stock-row strong")?.innerText.includes("600"), "inventory confirmation");
await click(".page-header button");
for (const name of ["plans", "carts", "recipes"])
  await click('a[href="#/' + name + '"]');
await visible(".search-field input");
input(".search-field input", "Омлет с шампиньонами");
await visible(".recipe-row");
const omelet = [...document.querySelectorAll(".recipe-row")].find((r) =>
  r.innerText.includes("Омлет с шампиньонами"),
);
if (!omelet) throw new Error("Missing recipe");
omelet.click();
await visible(".recipe-detail");
location.hash += "&servings=1.5";
await wait(() => el(".base-serving").innerText.includes("1,5"), "servings");
const recipePath = location.hash;
if (ios) await click(".page-header .secondary");
await click("section[aria-busy] button");
await wait(
  () => document.querySelectorAll(".store-price-result").length === 2,
  "two stores",
);
if (ios) await click(".store-price-result .external-link");
await click('a[href="#/chat"]');
await click('[aria-label="Настройки"]');
await click(".logout");
await visible(".auth-form");
if ((await fetch("/api/me")).status !== 401)
  throw new Error("Session survived logout");
await click(".segmented button:last-child");
credentials();
await click(".auth-form .primary");
await visible(".composer textarea");
if (!ios) {
  location.hash = recipePath;
  await visible(".recipe-detail");
  await click(".page-header .secondary");
}
return true;
