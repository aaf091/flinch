/*
 * Flinch quiz events for Moodle (local_flinch). Loaded only on the quiz pages an admin chose.
 *
 * Sends counts, types and timing only, through Flinch.track:
 *   quiz_page         attempt (salted hash), page number, page type, questions on the page
 *   question_shown    question slot, question type, word count of the question
 *   answer_change     question slot, choice or text (never the answer)
 *   paste             question slot, size range (under 20, under 200, or more characters; never the text)
 *   nav               how the student moved: next, previous, or the quiz navigation panel
 *   answer_submitted  time on the page in ms, questions on the page
 *   quiz_end          the attempt was submitted
 * Never question text, answers, names or user ids. Never throws into the page.
 */
(function () {
  "use strict";
  var me = document.currentScript || {};
  var data = me.dataset || {};
  var t0 = Date.now(), queue = [], tries = 0;

  function send() {
    if (window.Flinch && typeof window.Flinch.track === "function") {
      while (queue.length) { try { var e = queue.shift(); window.Flinch.track(e[0], e[1]); } catch (_) {} }
      return;
    }
    if (tries++ < 50) setTimeout(send, 200);    // the SDK loads async: wait up to 10 seconds, then give up
  }
  function track(name, payload) { queue.push([name, payload]); send(); }

  function slot(el) {
    var q = el && el.closest ? el.closest(".que") : null;
    var m = q && q.id ? /-(\d+)$/.exec(q.id) : null;
    return m ? Number(m[1]) : null;
  }
  function qtype(q) {
    var known = ["multichoice", "truefalse", "shortanswer", "numerical", "essay", "match", "ddwtos", "gapselect"];
    for (var i = 0; i < known.length; i++) if (q.classList.contains(known[i])) return known[i];
    return "other";
  }
  function words(el) {
    var t = el ? (el.innerText || el.textContent || "") : "";
    var m = t.trim().match(/\S+/g);
    return m ? m.length : 0;
  }

  function start() {
    var qs = document.querySelectorAll(".que");
    track("quiz_page", { attempt: data.attempt || "", page: Number(data.page || 0), pagetype: data.pagetype || "",
                         n: qs.length });
    for (var i = 0; i < qs.length; i++) {
      track("question_shown", { q: slot(qs[i]), type: qtype(qs[i]), words: words(qs[i].querySelector(".qtext")) });
    }

    var lastText = {};
    document.addEventListener("change", function (e) {
      var s = slot(e.target);
      if (s === null) return;
      if (/^(radio|checkbox)$/.test(e.target.type || "") || e.target.tagName === "SELECT") {
        track("answer_change", { q: s, kind: "choice" });
      }
    }, true);
    document.addEventListener("input", function (e) {
      var s = slot(e.target), now = Date.now();
      if (s === null || !/^(TEXTAREA|INPUT)$/.test(e.target.tagName) || /^(radio|checkbox)$/.test(e.target.type || "")) return;
      if (now - (lastText[s] || 0) < 2000) return;     // one event per burst of typing, not per key
      lastText[s] = now;
      track("answer_change", { q: s, kind: "text" });
    }, true);
    document.addEventListener("paste", function (e) {
      var s = slot(e.target), n = 0;
      try { n = ((e.clipboardData && e.clipboardData.getData("text")) || "").length; } catch (_) {}
      track("paste", { q: s, size: n < 20 ? "under_20" : n < 200 ? "under_200" : "200_plus" });
    }, true);
    document.addEventListener("click", function (e) {
      var t = e.target.closest ? e.target.closest("a, input, button") : null;
      if (!t) return;
      if (t.closest(".qn_buttons, #mod_quiz_navblock")) track("nav", { via: "panel" });
      else if (t.id === "mod_quiz-next-nav") track("nav", { via: "next" });
      else if (t.id === "mod_quiz-prev-nav") track("nav", { via: "prev" });
    }, true);
    var form = document.getElementById("responseform");
    if (form) {
      form.addEventListener("submit", function () {
        track("answer_submitted", { ms: Date.now() - t0, n: qs.length });
        if (window.Flinch) try { window.Flinch.flush(); } catch (_) {}
      }, true);
    }
    if (data.pagetype === "mod-quiz-summary") {
      document.addEventListener("submit", function (e) {
        if (e.target && e.target.querySelector && e.target.querySelector("input[name=finishattempt]")) {
          track("quiz_end", { attempt: data.attempt || "" });
          if (window.Flinch) try { window.Flinch.flush(); } catch (_) {}
        }
      }, true);
    }
  }

  try {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
    else start();
  } catch (_) { /* never break the quiz */ }
})();
