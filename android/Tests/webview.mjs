import { readFileSync } from "node:fs";
import { setTimeout as pause } from "node:timers/promises";

const endpoint = "http://localhost:" + process.argv[2] + "/json";
const script = readFileSync("ios/Tests/smoke.js", "utf8");
const timeout = setTimeout(() => {
  console.error("Android WebView timeout");
  process.exit(1);
}, 50000);
let target;
for (let i = 0; i < 80 && !target; i++) {
  await pause(150);
  const pages = await fetch(endpoint)
    .then((response) => response.json())
    .catch(() => []);
  target = pages.find((page) => page.url === "http://localhost:8080/");
}
if (!target) throw new Error("Debug WebView not found");
const socket = new WebSocket(target.webSocketDebuggerUrl);
try {
  await new Promise((resolve, reject) => {
    socket.onerror = () => reject(new Error("WebView connection failed"));
    socket.onopen = () =>
      socket.send(
        JSON.stringify({
          id: 1,
          method: "Runtime.evaluate",
          params: {
            expression: "(async () => {" + script + "})()",
            awaitPromise: true,
            returnByValue: true,
          },
        }),
      );
    socket.onmessage = ({ data }) => {
      const message = JSON.parse(data);
      if (message.id !== 1) return;
      const result = message.result?.result;
      if (result?.value === true) resolve();
      else
        reject(
          new Error(
            result?.description ||
              message.error?.message ||
              "WebView test failed",
          ),
        );
    };
  });
} finally {
  socket.close();
  clearTimeout(timeout);
}
