/* T-202 main page logic — frozen IDs/semantics per .orchestrator/INTERFACES.md §3. */

// Shared log() helper: every event appends an `EV|<id>|ok` line to #log.
function log(id) {
  var li = document.createElement("li");
  li.textContent = "EV|" + id + "|ok";
  document.getElementById("log").appendChild(li);
}

document.body.dataset.ready = "1";

// #btn-rerender — click replaces the whole #panel div (new DOM objects, same IDs),
// then EV|btn-rerender|ok is appended. Event delegation from <body> (which is never
// replaced) keeps the handler working across replacements.
document.body.addEventListener("click", function (e) {
  if (e.target && e.target.id === "btn-rerender") {
    var panel = document.getElementById("panel");
    var clone = panel.cloneNode(true);
    panel.parentNode.replaceChild(clone, panel);
    log("btn-rerender");
  }
});

// #btn-text — displays exactly the text `Save changes` (set in index.html).
document.getElementById("btn-text").addEventListener("click", function () {
  log("btn-text");
});

// #btn-delayed — NOT in the DOM at load; injected ~1200 ms later.
setTimeout(function () {
  var b = document.createElement("button");
  b.id = "btn-delayed";
  b.textContent = "delayed action";
  b.addEventListener("click", function () { log("btn-delayed"); });
  document.getElementById("panel").appendChild(b);
}, 1200);

// Open shadow root: #so-input + #so-btn -> page-level log EV|so-btn|ok.
(function () {
  var host = document.getElementById("shadow-open-host");
  var root = host.attachShadow({ mode: "open" });
  root.innerHTML =
    '<input id="so-input" type="text" placeholder="open shadow input">' +
    '<button id="so-btn">open shadow btn</button>';
  root.getElementById("so-btn").addEventListener("click", function () { log("so-btn"); });
})();

// Closed shadow root — page JS cannot see inside; bhkit ops pierce it via the
// CDP DOM domain (getDocument pierce=True). The inner button logs EV|sc-btn|ok
// into the same page log (same JS realm), so an ops click can be verified.
(function () {
  var host = document.getElementById("shadow-closed-host");
  var root = host.attachShadow({ mode: "closed" });
  root.innerHTML =
    '<input id="sc-input" type="text" placeholder="closed shadow input">' +
    '<button id="sc-btn">closed shadow btn</button>';
  root.getElementById("sc-btn").addEventListener("click", function () { log("sc-btn"); });
})();

// #canvas-btn — 200x80 canvas painted as a rounded button labelled `Canvas OK`;
// a click anywhere inside -> EV|canvas-btn|ok.
(function () {
  var c = document.getElementById("canvas-btn");
  var ctx = c.getContext("2d");
  ctx.fillStyle = "#e8e8e8";
  ctx.fillRect(0, 0, 200, 80);
  ctx.strokeStyle = "#333";
  ctx.lineWidth = 4;
  ctx.beginPath();
  if (typeof ctx.roundRect === "function") {
    ctx.roundRect(2, 2, 196, 76, 10);
  } else {
    ctx.rect(2, 2, 196, 76);
  }
  ctx.stroke();
  ctx.fillStyle = "#111";
  ctx.font = "20px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText("Canvas OK", 100, 40);
  c.addEventListener("click", function () { log("canvas-btn"); });
})();

// Upload inputs — change -> EV|upload|... with the received filename.
document.getElementById("upload-visible").addEventListener("change", function () {
  log("upload|visible:" + (this.files.length ? this.files[0].name : ""));
});
document.getElementById("upload-hidden").addEventListener("change", function () {
  log("upload|hidden:" + (this.files.length ? this.files[0].name : ""));
});

// Blob download link — download="hello.txt" (navigation deferred).
document.getElementById("link-blob-download").addEventListener("click", function (e) {
  e.preventDefault();
  var blob = new Blob(["hello from blob"], { type: "text/plain" });
  var a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "hello.txt";
  document.body.appendChild(a);
  a.click();
  setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
});

// #btn-popup — window.open('/popup.html','popup1').
document.getElementById("btn-popup").addEventListener("click", function () {
  window.open("/popup.html", "popup1");
});

// #btn-alert — alert("confirm me"); EV|btn-alert|ok appended AFTER the dialog is handled.
document.getElementById("btn-alert").addEventListener("click", function () {
  alert("confirm me");
  log("btn-alert");
});

// #btn-toast — click logs EV|btn-toast|ok; ~300 ms later .toast-error `Something failed`.
document.getElementById("btn-toast").addEventListener("click", function () {
  log("btn-toast");
  setTimeout(function () {
    var t = document.createElement("div");
    t.className = "toast-error";
    t.textContent = "Something failed";
    document.body.appendChild(t);
  }, 300);
});

// #slow-region — `loading…` replaced by `SLOW OK` when /api/slow resolves (~1.5 s).
fetch("/api/slow").then(function (r) { return r.text(); }).then(function (txt) {
  document.getElementById("slow-region").textContent = txt;
});

// #overlay-btn sits ~30px from the top, deliberately covered by #sticky-overlay.
document.getElementById("overlay-btn").addEventListener("click", function () {
  log("overlay-btn");
});

// M2 (T-210): #btn-api-gated + #gated-result — bounded-interception target
// (INTERFACES §3 M2 additions). Injected here so index.html stays untouched.
// Success -> #gated-result "GATED|<state>" + EV|api-gated|<state>|ok;
// any failure (rejection, non-2xx, bad JSON) -> "GATED|error" + EV|api-gated|error.
(function () {
  var b = document.createElement("button");
  b.id = "btn-api-gated";
  b.textContent = "API gated";
  var out = document.createElement("div");
  out.id = "gated-result";
  var logEl = document.getElementById("log");
  document.body.insertBefore(b, logEl);
  document.body.insertBefore(out, logEl);
  b.addEventListener("click", function () {
    fetch("/api/gated").then(function (r) {
      if (!r.ok) throw new Error("http " + r.status);
      return r.json();
    }).then(function (j) {
      var state = j && j.state;
      if (typeof state !== "string" || !state) throw new Error("bad json");
      out.textContent = "GATED|" + state;
      log("api-gated|" + state);
    }).catch(function () {
      out.textContent = "GATED|error";
      var li = document.createElement("li");
      li.textContent = "EV|api-gated|error";
      logEl.appendChild(li);
    });
  });
})();

// M3 (T-213, INTERFACES §3): #btn-part-cover sits under #part-cover-overlay,
// a sibling covering only its central region — the center hit-test reaches
// the overlay, edge/corner points reach the button. A real click on a clean
// point -> EV|part-cover|ok.
document.getElementById("btn-part-cover").addEventListener("click", function () {
  log("part-cover");
});

