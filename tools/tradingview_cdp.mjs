import fs from "node:fs/promises";

const BASE = "http://127.0.0.1:9222";

async function target() {
  const tabs = await (await fetch(`${BASE}/json`)).json();
  const page = tabs.find((tab) => tab.type === "page" && tab.url.includes("tradingview.com/chart"));
  if (!page) throw new Error("TradingView tab not found on Chrome debugging port 9222");
  return page;
}

function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let id = 0;
  const pending = new Map();
  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(JSON.stringify(msg.error)));
      else resolve(msg.result);
    }
  };
  return new Promise((resolve, reject) => {
    ws.onerror = reject;
    ws.onopen = () => {
      resolve({
        send(method, params = {}) {
          const msgId = ++id;
          ws.send(JSON.stringify({ id: msgId, method, params }));
          return new Promise((resolve, reject) => pending.set(msgId, { resolve, reject }));
        },
        close() {
          ws.close();
        },
      });
    };
  });
}

async function main() {
  const command = process.argv[2] || "shot";
  const page = await target();
  const cdp = await connect(page.webSocketDebuggerUrl);
  try {
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");
    await cdp.send("DOM.enable");
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: 1500,
      height: 950,
      deviceScaleFactor: 1,
      mobile: false,
    });

    if (command === "eval") {
      const expression = process.argv.slice(3).join(" ");
      const result = await cdp.send("Runtime.evaluate", {
        expression,
        returnByValue: true,
        awaitPromise: true,
      });
      console.log(JSON.stringify(result.result?.value ?? result.result ?? null, null, 2));
      return;
    }

    if (command === "click") {
      const x = Number(process.argv[3]);
      const y = Number(process.argv[4]);
      await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none" });
      await cdp.send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", clickCount: 1 });
      await cdp.send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", clickCount: 1 });
      return;
    }

    if (command === "drag") {
      const x1 = Number(process.argv[3]);
      const y1 = Number(process.argv[4]);
      const x2 = Number(process.argv[5]);
      const y2 = Number(process.argv[6]);
      await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: x1, y: y1, button: "none" });
      await cdp.send("Input.dispatchMouseEvent", { type: "mousePressed", x: x1, y: y1, button: "left", clickCount: 1 });
      const steps = 24;
      for (let i = 1; i <= steps; i += 1) {
        const x = x1 + ((x2 - x1) * i) / steps;
        const y = y1 + ((y2 - y1) * i) / steps;
        await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "left", buttons: 1 });
      }
      await cdp.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: x2, y: y2, button: "left", clickCount: 1 });
      return;
    }

    if (command === "key") {
      const text = process.argv.slice(3).join(" ");
      await cdp.send("Input.insertText", { text });
      return;
    }

    if (command === "press") {
      const key = process.argv[3];
      const code = process.argv[4] || key;
      const windowsVirtualKeyCode = Number(process.argv[5] || 0);
      await cdp.send("Input.dispatchKeyEvent", { type: "keyDown", key, code, windowsVirtualKeyCode });
      await cdp.send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode });
      return;
    }

    await new Promise((resolve) => setTimeout(resolve, 1000));
    const shot = await cdp.send("Page.captureScreenshot", { format: "png", fromSurface: true });
    const out = process.argv[3] || "tradingview.png";
    await fs.writeFile(out, Buffer.from(shot.data, "base64"));
    console.log(out);
  } finally {
    cdp.close();
  }
}

main().catch((error) => {
  console.error(error.stack || String(error));
  process.exit(1);
});
