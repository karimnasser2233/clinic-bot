/* ClinicBot web chat widget — talks to POST /api/chat (same agent as WhatsApp).
   Session id lives in localStorage; name/phone are picked up from a
   completed website booking so the agent knows who you are. */
(function () {
  var KEY = "clinicbot-web-session";
  var sessionId = localStorage.getItem(KEY);
  if (!sessionId) {
    sessionId = Math.random().toString(16).slice(2) + Date.now().toString(16);
    localStorage.setItem(KEY, sessionId);
  }

  var fab = document.getElementById("chat-fab");
  var panel = document.getElementById("chat-panel");
  var log = document.getElementById("chat-log");
  var form = document.getElementById("chat-form");
  var input = document.getElementById("chat-input");
  var closeBtn = document.getElementById("chat-close");
  var opened = false;

  function addMsg(text, cls) {
    var div = document.createElement("div");
    div.className = "msg " + cls;
    div.textContent = text;
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
  }

  function toggle(open) {
    panel.classList.toggle("open", open);
    if (open && !opened) {
      opened = true;
      addMsg("أهلًا بيك في " + (window.CLINIC_NAME || "العيادة") + " 🙂\nعايز تحجز ميعاد؟ قولي الخدمة واليوم المناسب، أو اسألني عن أي خدمة وسعرها.", "bot");
    }
    if (open) input.focus();
  }

  fab.addEventListener("click", function () { toggle(!panel.classList.contains("open")); });
  closeBtn.addEventListener("click", function () { toggle(false); });

  form.addEventListener("submit", async function (e) {
    e.preventDefault();
    var text = input.value.trim();
    if (!text) return;
    addMsg(text, "user");
    input.value = "";
    var body = { session_id: sessionId, message: text };
    var name = localStorage.getItem("clinicbot-name");
    var phone = localStorage.getItem("clinicbot-phone");
    if (name) body.name = name;
    if (phone) body.phone = phone;
    try {
      var resp = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      var data = await resp.json();
      addMsg(data.reply || "حصلت مشكلة — جرب تاني.", "bot");
      if (data.needs_human) {
        addMsg("حوّلتك لحد من العيادة وهيرد عليك بنفسه.", "sys");
      }
    } catch (err) {
      addMsg("مش قادر أوصل للعيادة دلوقتي — جرب تاني بعد شوية.", "bot");
    }
  });
})();
