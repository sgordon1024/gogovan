"use strict";

(() => {
  const canvas = document.querySelector("#camera-frame");
  const output = canvas.getContext("2d", { alpha: false });
  const status = document.querySelector("#camera-status");
  const toggle = document.querySelector("#connection-toggle");
  const message = document.querySelector("#signal-message");
  const clock = document.querySelector("#frame-time");
  const pad = document.querySelector(".direction-pad");
  const buttons = [...pad.querySelectorAll("button")];
  const panValue = document.querySelector("#pan-value");
  const tiltValue = document.querySelector("#tilt-value");
  const announcement = document.querySelector("#pose-announcement");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const timeFormat = new Intl.DateTimeFormat(undefined, {
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false
  });

  // Illustrative angular limits. Physical travel is determined during commissioning.
  const maxPan = 150;
  const maxTilt = 25;
  const panStep = 10;
  const tiltStep = 5;
  let pan = 0;
  let tilt = 0;
  let connection = "connecting";
  let timer = null;

  if (!output) {
    status.textContent = "Simulator unavailable";
    message.textContent = "This browser could not display the feed.";
    return;
  }

  // Build the wide landscape once, then sample it like a camera viewport.
  const landscape = document.createElement("canvas");
  landscape.width = 4200;
  landscape.height = 1000;
  const scene = landscape.getContext("2d", { alpha: false });
  if (!scene) {
    status.textContent = "Simulator unavailable";
    message.textContent = "This browser could not display the panorama.";
    return;
  }
  const width = landscape.width;
  const height = landscape.height;
  let seed = 217;
  function random() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  }

  function polygon(points, color) {
    scene.fillStyle = color;
    scene.beginPath();
    scene.moveTo(...points[0]);
    for (const point of points.slice(1)) scene.lineTo(...point);
    scene.closePath();
    scene.fill();
  }

  function ridge(base, relief, scale, color, flank, phase) {
    const crest = [];
    for (let x = -12; x <= width + 12; x += 6) {
      const p = x / scale + phase;
      const shape = 0.54 * Math.abs(Math.sin(p)) + 0.25 * Math.sin(2.7 * p) +
        0.14 * Math.sin(6.1 * p) + 0.07 * Math.sin(15 * p);
      crest.push([x, base - relief * shape + random() * 2]);
    }
    polygon([...crest, [width + 12, height], [-12, height]], color);
    for (let i = 1; i < crest.length - 3; i++) {
      if (crest[i + 1][1] < crest[i][1] || random() < 0.45) continue;
      const [x, y] = crest[i];
      polygon([crest[i], crest[i + 2], [x + 14 + random() * 36, y + 15 + relief * 0.35]], flank);
    }
  }

  function yucca(x, y, size) {
    scene.save();
    scene.translate(x, y);
    scene.scale(size, size);
    scene.lineCap = "round";
    function stem(points, thickness) {
      scene.beginPath();
      scene.moveTo(...points[0]);
      for (const point of points.slice(1)) scene.lineTo(...point);
      scene.strokeStyle = "#594b3c";
      scene.lineWidth = thickness;
      scene.stroke();
      const [cx, cy] = points[points.length - 1];
      for (let i = 0; i < 26; i++) {
        const angle = (i / 26) * Math.PI * 2 + random() * 0.15;
        const len = 4 + random() * 5;
        polygon([[cx - 1.3, cy], [cx + len * Math.cos(angle), cy + len * Math.sin(angle)], [cx + 1.3, cy + 1]],
          i % 2 === 0 ? "#46503e" : "#696b4e");
      }
    }
    stem([[0, 0], [1, -15], [-2, -27], [0, -36]], 4.7);
    stem([[0, -13], [-8, -18], [-10, -26]], 3.4);
    stem([[0, -21], [7, -23], [10, -31]], 3.3);
    scene.restore();
  }

  function buildLandscape() {
    const sky = scene.createLinearGradient(0, 0, 0, 500);
    sky.addColorStop(0, "#7393aa");
    sky.addColorStop(0.51, "#9fb6c2");
    sky.addColorStop(0.76, "#e4cfb8");
    sky.addColorStop(1, "#f4d1aa");
    scene.fillStyle = sky;
    scene.fillRect(0, 0, width, height);

    const glow = scene.createRadialGradient(2307, 371, 5, 2307, 371, 200);
    glow.addColorStop(0, "#fff3cd");
    glow.addColorStop(0.1, "#fff0c8b0");
    glow.addColorStop(1, "#ffdfae00");
    scene.fillStyle = glow;
    scene.fillRect(2107, 171, 400, 400);
    scene.fillStyle = "#fff5d7";
    scene.beginPath();
    scene.arc(2307, 371, 9, 0, 2 * Math.PI);
    scene.fill();

    ridge(437, 78, 216, "#9c99a4", "#85879655", 1.3);
    ridge(466, 86, 242, "#a8908b", "#877f8155", 0.5);
    ridge(482, 58, 149, "#b39686", "#89796f55", 2.3);
    ridge(488, 25, 183, "#9b8c73", "#85796366", 3.9);

    const sand = scene.createLinearGradient(0, 482, 0, height);
    sand.addColorStop(0, "#c9b596");
    sand.addColorStop(0.3, "#ccae89");
    sand.addColorStop(1, "#a18567");
    const horizon = [];
    for (let x = 0; x <= width; x += 10) horizon.push([x, 486 + 3 * Math.sin(x / 170)]);
    polygon([...horizon, [width, height], [0, height]], sand);

    // A winding sandy two-track gives the pan and tilt controls a fixed reference.
    scene.fillStyle = "#dbc3a0";
    scene.beginPath();
    scene.moveTo(2072, 484);
    scene.bezierCurveTo(1930, 530, 2320, 499, 2240, 577);
    scene.bezierCurveTo(2200, 620, 1860, 750, 1580, 1000);
    scene.lineTo(2330, 1000);
    scene.bezierCurveTo(2300, 763, 2408, 600, 2304, 553);
    scene.bezierCurveTo(2245, 505, 1989, 514, 2080, 484);
    scene.fill();

    for (let i = 0; i < 14500; i++) {
      const x = random() * width;
      const y = 490 + random() * (height - 490);
      const depth = (y - 490) / 510;
      scene.fillStyle = i % 2 ? "#796d5030" : "#fff3d02f";
      scene.fillRect(x, y, (0.6 + random() * 4) * (0.5 + depth), 0.6 + depth);
    }

    // Draw the foreground from far to near so nearer plants obscure those behind them.
    for (let i = 0; i < 3300; i++) {
      const x = random() * width;
      const d = i / 3300;
      const y = 490 + 510 * d * d;
      if (Math.abs(x - (2205 - 170 * d)) < 50 + 135 * d) continue;
      const size = (0.2 + d * d * 2.3) * (0.5 + random());
      scene.fillStyle = "#54463830";
      scene.beginPath();
      scene.ellipse(x - 5 * size, y, 8 * size, 1.4 * size, -0.08, 0, 2 * Math.PI);
      scene.fill();
      if (random() < 0.04) {
        yucca(x, y, size * 0.8);
      } else if (random() < 0.66) {
        for (let j = 0; j < 7; j++) {
          const spread = (random() - 0.5) * 11 * size;
          polygon([[x - size, y], [x + spread, y - (1 + random() * 5) * size], [x + size, y]],
            j % 2 ? "#666a50" : "#898468");
        }
      } else {
        polygon([[x - size * 3, y], [x - size, y - 2 * size], [x + size, y - 2.3 * size], [x + size * 3, y]], "#998571");
      }
    }

    // Local landmarks: two Joshua trees and a small rust-colored tent.
    yucca(1835, 550, 1.85);
    yucca(2395, 560, 2.2);
    polygon([[1963, 531], [1985, 512], [2009, 513], [2023, 533]], "#ac6846");
    polygon([[1963, 531], [1985, 512], [1996, 531]], "#cf9058");
    polygon([[1973, 530], [1984, 517], [1990, 531]], "#5c5147");
  }

  function frame() {
    if (connection !== "connected" || document.hidden) return;
    const x = (width - canvas.width) / 2 + pan * 10;
    const y = 265 - tilt * 8;
    output.drawImage(landscape, x, y, canvas.width, canvas.height,
      0, 0, canvas.width, canvas.height);
    if (!reducedMotion.matches) {
      const seconds = performance.now() / 1000;
      const birdX = 1640 + (seconds * 13) % 1000 - x;
      output.strokeStyle = "#58585c";
      output.lineWidth = 1.4;
      for (let i = 0; i < 3; i++) {
        const bx = birdX + i * 13;
        const by = 354 - i * 5 - y + 2 * Math.sin(seconds + i);
        const wing = 2.6 * Math.sin(seconds * 3.4 + i);
        output.beginPath();
        output.moveTo(bx - 4, by - wing);
        output.quadraticCurveTo(bx - 1, by - 1.5, bx, by + 1);
        output.quadraticCurveTo(bx + 1, by - 1.5, bx + 4, by - wing);
        output.stroke();
      }
    }
    clock.textContent = timeFormat.format(new Date());
  }

  function scheduleFrames() {
    window.clearInterval(timer);
    if (connection === "connected" && !document.hidden) {
      frame();
      timer = window.setInterval(frame, reducedMotion.matches ? 1000 : 140);
    }
  }

  function updateControls() {
    panValue.textContent = pan + "°";
    tiltValue.textContent = tilt + "°";
    const atLimit = {
      left: pan <= -maxPan, right: pan >= maxPan,
      up: tilt >= maxTilt, down: tilt <= -maxTilt
    };
    for (const button of buttons) {
      button.disabled = connection !== "connected" || !!atLimit[button.dataset.move];
    }
  }

  function move(direction) {
    if (connection !== "connected") return;
    switch (direction) {
      case "left": pan = Math.max(-maxPan, pan - panStep); break;
      case "right": pan = Math.min(maxPan, pan + panStep); break;
      case "up": tilt = Math.min(maxTilt, tilt + tiltStep); break;
      case "down": tilt = Math.max(-maxTilt, tilt - tiltStep); break;
      case "center": pan = 0; tilt = 0; break;
      default: return;
    }
    updateControls();
    announcement.textContent = "Pan " + pan + " degrees, tilt " + tilt + " degrees.";
    frame();
  }

  function setConnection(next) {
    connection = next;
    const connected = next === "connected";
    status.dataset.state = next;
    status.textContent = { connected: "Simulator connected", disconnected: "Simulator disconnected",
      connecting: "Connecting simulator…" }[next];
    message.textContent = next === "connecting" ? "Connecting simulator…" : "Feed disconnected";
    message.hidden = connected;
    clock.hidden = !connected;
    if (!connected) output.clearRect(0, 0, canvas.width, canvas.height);
    toggle.textContent = next === "disconnected" ? "Reconnect" : "Disconnect";
    toggle.disabled = next === "connecting";
    updateControls();
    scheduleFrames();
  }

  pad.addEventListener("click", event => {
    const button = event.target.closest("[data-move]");
    if (button) move(button.dataset.move);
  });
  const keyMap = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", Home: "center" };
  document.addEventListener("keydown", event => {
    if (connection !== "connected" || event.ctrlKey || event.metaKey || event.altKey ||
        event.target.closest("a, input, textarea, select, [contenteditable]")) return;
    if (Object.hasOwn(keyMap, event.key)) {
      event.preventDefault();
      move(keyMap[event.key]);
    }
  });
  toggle.addEventListener("click", () => {
    if (connection === "connected") {
      setConnection("disconnected");
    } else if (connection === "disconnected") {
      setConnection("connecting");
      window.setTimeout(() => setConnection("connected"), 350);
    }
  });
  document.addEventListener("visibilitychange", scheduleFrames);
  reducedMotion.addEventListener("change", scheduleFrames);
  buildLandscape();
  setConnection("connected");
})();
