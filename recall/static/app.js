const $ = (s) => document.querySelector(s),
  main = $("main");
const escapeHTML = (value) =>
  String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const sample =
  "The hippocampus helps turn new experiences into lasting memories. Spaced repetition strengthens recall by increasing the interval between reviews. Retrieval practice involves recalling information without looking at notes. Sleep supports memory consolidation. Interleaving mixes related topics during a study session.";
let timer,
  poll,
  deck,
  id,
  index,
  answers,
  register = true;
function notify(message) {
  clearTimeout(timer);
  $("#notice").textContent = message;
  $("#notice").hidden = false;
  timer = setTimeout(() => ($("#notice").hidden = true), 5000);
}
async function api(path, body, method) {
  const form = body instanceof FormData;
  const response = await fetch("/api/" + path, {
    method: method || (body ? "POST" : "GET"),
    headers: {
      "X-Recall": "1",
      ...(form ? {} : { "Content-Type": "application/json" }),
    },
    body: form ? body : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 && path !== "session") {
      welcome();
      throw Error("Please sign in.");
    }
    throw Error(
      typeof data.detail === "string"
        ? data.detail
        : "Check your input or try again later.",
    );
  }
  return data;
}
window.addEventListener("unhandledrejection", (e) => {
  notify(e.reason.message);
});
function welcome() {
  $("#user").innerHTML =
    '<button class="link" id="switch">' +
    (register ? "Sign in" : "Create account") +
    "</button>";
  main.innerHTML = `<div class="hero"><div><span class="tag">Your study companion</span>
 <h1>Less rereading.<br>More <em>recall.</em></h1>
 <p>Turn a chapter or a page of notes into flashcards, practice quizzes and answers backed by your own text.</p>
 <button class="yellow" id="example">Try a sample quiz →</button></div>
 <form class="box"><h2>${register ? "Start studying" : "Welcome back"}</h2>
 <small>${register ? "Create an account to save your study sets." : "Sign in to open your library."}</small>
 <label>Username<input name="name" autocomplete="username" required pattern="[A-Za-z0-9_\\-]{3,32}" placeholder="Letters, numbers, _ or -"></label>
 <label>Password<input name="password" autocomplete="${register ? "new" : "current"}-password" type="password" minlength="10" maxlength="128" required placeholder="At least 10 characters"></label>
 <button class="primary">${register ? "Create account" : "Sign in"} →</button></form></div>`;
  $("#switch").onclick = () => {
    register = !register;
    welcome();
  };
  $("#example").onclick = () => {
    deck = {
      title: "How memory works",
      cards: [
        {
          question: "Which brain region helps form lasting memories?",
          answer: "Hippocampus",
          distractors: ["Medulla", "Retina", "Brainstem"],
        },
        {
          question: "What is retrieval practice?",
          answer: "Recalling without notes",
          distractors: [
            "Rereading a page",
            "Copying a diagram",
            "Highlighting a paragraph",
          ],
        },
        {
          question: "What changes with spaced repetition?",
          answer: "Time between reviews",
          distractors: [
            "Font size",
            "Language of the text",
            "Length of each word",
          ],
        },
      ],
    };
    id = null;
    $("#user").innerHTML = "";
    study("Quiz");
  };
  $("form").onsubmit = async (e) => {
    e.preventDefault();
    await api("session", {
      ...Object.fromEntries(new FormData(e.target)),
      register,
    });
    library();
  };
}
async function library() {
  const first = await api("decks");
  $("#user").innerHTML =
    escapeHTML(first.name) +
    ' <button class="link" id="logout">Sign out</button>';
  $("#logout").onclick = async () => {
    clearTimeout(poll);
    await api("session", undefined, "DELETE");
    location.reload();
  };
  main.innerHTML = `<div class="library"><div><span class="tag">My workspace</span><h1>Study sets</h1><div id="sets"></div></div>
 <form class="box"><h2>New study set</h2>
 <small>${first.online ? "AI mode · Text is sent to OpenAI." : "Local mode · Keyword search and fill-in-the-blank quizzes."}</small>
 <label>Title<input name="title" required maxlength="100" placeholder="e.g. Cell biology"></label>
 <label>Upload PDF or TXT · Up to 5 MB<input type="file" name="file" accept=".pdf,.txt"></label>
 <label>Or paste notes<textarea name="notes" maxlength="150000" placeholder="Paste a few sentences here…"></textarea></label>
 <button type="button" class="link" id="sample">Use sample notes</button>
 <button class="primary">Create study set →</button></form></div>`;
  const form = $("form");
  $("#sample").onclick = () => {
    form.reset();
    form.elements.title.value = "How memory works";
    form.elements.notes.value = sample;
    form.elements.notes.disabled = false;
  };
  form.elements.file.onchange = () =>
    (form.elements.notes.disabled = !!form.elements.file.files.length);
  form.onsubmit = async (e) => {
    e.preventDefault();
    const data = new FormData(form);
    if (!data.get("file").name) data.delete("file");
    form.querySelector(".primary").disabled = true;
    try {
      await api("decks", data);
      form.reset();
      form.elements.notes.disabled = false;
      await refresh();
    } finally {
      form.querySelector(".primary").disabled = false;
    }
  };
  refresh(first);
}
async function refresh(data) {
  clearTimeout(poll);
  const list = $("#sets");
  const { decks } = data || (await api("decks"));
  if (!list || list !== $("#sets")) return;
  list.innerHTML =
    decks
      .map(
        (d) =>
          `<div class="set row"><div><button class="link" data-open="${d.id}" ${d.state === "ready" ? "" : "disabled"}>${escapeHTML(d.title)}</button><br><small>${escapeHTML(d.error || (d.state === "ready" ? (d.runs ? "Best " + d.best + "% · " + d.runs + " attempts" : "Ready to study") : "Preparing…"))}</small></div><button data-remove="${d.id}" class="link">Delete</button></div>`,
      )
      .join("") ||
    '<div class="empty">Your library is empty. Add notes or use the sample to make your first set.</div>';
  if (decks.some((d) => !["ready", "failed"].includes(d.state)))
    poll = setTimeout(() => refresh(), 1700);
}
function study(tab = "Overview") {
  clearTimeout(poll);
  index = 0;
  answers = [];
  main.innerHTML = `<div class="study"><div class="row"><a href="/" class="link">← ${id ? "My library" : "Home"}</a>${id ? '<button id="share">Share quiz</button>' : ""}</div>
 <div id="sharing"></div><h1>${escapeHTML(deck.title)}</h1>
 ${id ? '<div class="tabs">' + ["Overview", "Flashcards", "Quiz", "Ask"].map((t) => `<button data-tab="${t}" class="${tab === t ? "active" : ""}">${t}</button>`).join("") + "</div>" : ""}
 <section></section></div>`;
  if (id) $("#share").onclick = share;
  if (tab === "Overview") {
    const d = deck.details;
    $("section").innerHTML =
      `<div class="box"><span class="tag">Summary · ${deck.cards.length} cards</span><p>${escapeHTML(deck.summary)}</p>
 <button class="yellow" data-tab="Flashcards">Review flashcards →</button>
 <details><summary>Generation details</summary>${escapeHTML(d.provider)} · ${escapeHTML(d.version)} · ${d.ms} ms ${d.model ? " · " + escapeHTML(d.model) + " · " + (d.input_tokens + d.output_tokens) + " tokens · $" + d.estimated_usd.toFixed(5) : ""} ${d.fallback ? " · local fallback" : ""}</details>${feedback(deck.trace)}</div>`;
  } else if (tab === "Flashcards") card();
  else if (tab === "Quiz") quiz();
  else ask();
}
function feedback(trace) {
  return `<hr>Helpful? <button data-vote="${trace}" value="true">Yes</button> <button data-vote="${trace}" value="false">No</button>`;
}
function share() {
  $("#sharing").innerHTML = deck.share
    ? `<label>Anyone with this link can read quiz questions and answers.<input readonly value="${location.origin}/?quiz=${deck.share}"></label><button id="toggle">Revoke link</button>`
    : '<p>Anyone with the link can read quiz questions and answers.</p><button id="toggle">Create public link</button>';
  if (deck.share) $("#sharing input").select();
  $("#toggle").onclick = async () => {
    deck.share = (
      await api("decks/" + id + "/share?enabled=" + !deck.share, {})
    ).share;
    share();
  };
}
function card(back = false) {
  const c = deck.cards[index];
  $("section").innerHTML =
    `<button class="card"><span class="tag">${back ? "Answer" : "Question"} · ${index + 1} / ${deck.cards.length}</span>${escapeHTML(back ? c.answer : c.question)}<small>${back ? "Page " + c.page + " · " + escapeHTML(c.quote) : "Click to reveal"}</small></button>
 <div class="row"><button id="prev" ${index ? "" : "disabled"}>← Previous</button><button class="primary" id="next">${index + 1 === deck.cards.length ? "Take quiz" : "Next"} →</button></div>`;
  $(".card").onclick = () => card(!back);
  $("#prev").onclick = () => {
    index--;
    card();
  };
  $("#next").onclick = () =>
    ++index === deck.cards.length ? study("Quiz") : card();
}
function quiz() {
  const c = deck.cards[index],
    options = [c.answer, ...c.distractors];
  for (let i = options.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [options[i], options[j]] = [options[j], options[i]];
  }
  $("section").innerHTML =
    `<div class="box"><span class="tag">Question ${index + 1} / ${deck.cards.length}</span><h2>${escapeHTML(c.question)}</h2>${options.map((o) => `<button class="option">${escapeHTML(o)}</button>`).join("")}<div id="result"></div></div>`;
  const buttons = document.querySelectorAll(".option");
  buttons.forEach(
    (b, i) =>
      (b.onclick = () => {
        answers.push(options[i]);
        buttons.forEach((x, j) => {
          x.disabled = true;
          if (options[j] === c.answer) x.classList.add("correct");
          else if (j === i) x.classList.add("wrong");
        });
        $("#result").innerHTML =
          `<p>${options[i] === c.answer ? "Correct!" : "Answer · " + escapeHTML(c.answer)}</p><button class="primary" id="next">${index + 1 === deck.cards.length ? "See score" : "Next"} →</button>`;
        $("#next").onclick = async () => {
          if (index + 1 < deck.cards.length) {
            index++;
            quiz();
            return;
          }
          const section = $("section");
          $("#next").disabled = true;
          const score = id
            ? (await api("decks/" + id + "/attempt", { answers })).score
            : Math.round(
                (100 *
                  answers.filter((a, i) => a === deck.cards[i].answer).length) /
                  answers.length,
              );
          section.innerHTML = `<div class="box"><span class="tag">Quiz complete</span><h1>${score}%</h1><button data-tab="Quiz">Try again</button> <a class="link" href="/">${id ? "My library" : "Study your own notes"}</a></div>`;
        };
      }),
  );
}
function ask() {
  $("section").innerHTML =
    '<form class="box"><label>Ask your notes<input name="question" required minlength="3" maxlength="400" placeholder="What does this chapter say about…"></label><button class="primary">Find answer</button><div id="answer"></div></form>';
  $("form").onsubmit = async (e) => {
    e.preventDefault();
    const out = $("#answer"),
      button = e.submitter;
    button.disabled = true;
    out.textContent = "Searching…";
    try {
      const a = await api("decks/" + id + "/ask", {
        question: e.target.elements.question.value,
      });
      out.innerHTML = `<small>${escapeHTML(a.provider)}</small><p>${escapeHTML(a.answer)}</p>${a.page ? "<blockquote>Page " + a.page + " · " + escapeHTML(a.quote) + "</blockquote>" : ""}${feedback(a.trace)}`;
    } catch (err) {
      out.textContent = err.message;
    } finally {
      button.disabled = false;
    }
  };
}
main.onclick = async (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  const { open, remove, tab, vote } = b.dataset;
  if (open) {
    deck = await api("decks/" + open);
    id = open;
    study();
  }
  if (tab) study(tab);
  if (remove && confirm("Delete this set, its scores and any shared link?")) {
    await api("decks/" + remove, undefined, "DELETE");
    refresh();
  }
  if (vote) {
    await api("decks/" + id + "/feedback/" + vote + "?helpful=" + b.value, {});
    notify("Feedback saved.");
  }
};
const token = new URLSearchParams(location.search).get("quiz");
if (token)
  api("public/" + encodeURIComponent(token))
    .then((data) => {
      deck = data;
      study("Quiz");
    })
    .catch(() => (main.textContent = "This link has expired."));
else
  library().catch((e) => {
    welcome();
    if (e.message !== "Please sign in.") notify(e.message);
  });
