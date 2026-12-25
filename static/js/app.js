function handleSubmitWithLoading(form, loadingText) {
  const confirmMsg = form.getAttribute("data-confirm");
  if (confirmMsg && !window.confirm(confirmMsg)) {
    return false;
  }
  const btn = form.querySelector('button[type="submit"]');
  if (btn) {
    if (btn.disabled) return false;
    btn.disabled = true;
    btn.dataset.originalText = btn.textContent;
    btn.textContent = loadingText || "Processing...";
  }
  return true;
}

function togglePasswordVisibility(inputId, btn) {
  const input = document.getElementById(inputId);
  if (!input) return;
  const showing = input.type === "text";
  input.type = showing ? "password" : "text";
  btn.textContent = showing ? "Show" : "Hide";
  btn.setAttribute("aria-pressed", String(!showing));
}

async function startAIAssessment() {
  const container = document.getElementById("assessment-container");
  const statusEl = document.getElementById("assessment-status");
  statusEl.innerHTML = `<span class="badge badge-info">Generating AI assessment questions...</span>`;

  const res = await fetch("/associate/assessment/start", { method: "POST" });
  const data = await res.json();
  if (!res.ok) {
    statusEl.innerHTML = `<span class="badge badge-danger">${data.error}</span>`;
    return;
  }

  statusEl.innerHTML = `<span class="badge badge-purple">Generated via ${data.provider}</span>`;
  container.innerHTML = data.questions.map(q => `
    <div class="list-item" data-qid="${q.id}">
      <strong>Q${q.id} [${q.topic}]:</strong> ${q.question}
      ${Object.entries(q.options).map(([k, v]) => `
        <label class="option-label">
          <input type="radio" name="assess_q_${q.id}" value="${k}" />
          <span><strong>${k}.</strong> ${v}</span>
        </label>
      `).join("")}
    </div>
  `).join("") + `<button class="btn btn-success" onclick="submitAIAssessment()">Submit Assessment</button>`;
}

async function submitAIAssessment() {
  const boxes = document.querySelectorAll("#assessment-container [data-qid]");
  const answers = {};
  boxes.forEach(box => {
    const qid = box.getAttribute("data-qid");
    const checked = box.querySelector(`input[name="assess_q_${qid}"]:checked`);
    if (checked) answers[qid] = checked.value;
  });

  const statusEl = document.getElementById("assessment-status");
  statusEl.innerHTML = `<span class="badge badge-info">Grading &amp; generating AI feedback...</span>`;

  const res = await fetch("/associate/assessment/submit", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ answers })
  });
  const data = await res.json();
  if (!res.ok) {
    statusEl.innerHTML = `<span class="badge badge-danger">${data.error}</span>`;
    return;
  }

  statusEl.innerHTML = `
    <div class="list-item">
      <strong>Score: ${data.score}%</strong> (${data.correct}/${data.total} correct)
      <span class="badge badge-purple">${data.provider}</span>
      <p style="margin-top:8px;">${data.feedback}</p>
      <p class="muted" style="margin-top:8px;">Refresh page to see updated Readiness Status.</p>
    </div>
  `;
}

let currentTrainerQuestions = [];

async function generateTrainerInterview() {
  const associateId = document.getElementById("trainer-associate-select").value;
  const statusEl = document.getElementById("trainer-status");
  const container = document.getElementById("trainer-questions-container");

  statusEl.innerHTML = `<span class="badge badge-info">Generating tailored AI interview questions...</span>`;
  const res = await fetch("/trainer/interview/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ associate_id: Number(associateId) })
  });
  const data = await res.json();
  if (!res.ok) {
    statusEl.innerHTML = `<span class="badge badge-danger">${data.error}</span>`;
    return;
  }

  currentTrainerQuestions = data.questions;
  statusEl.innerHTML = `<span class="badge badge-purple">Questions generated via ${data.provider}</span>`;
  container.innerHTML = data.questions.map(q => `
    <div class="list-item">
      <strong>Q${q.id} [${q.topic}]:</strong> ${q.question}
      <div class="muted" style="margin:6px 0;">Expected key points: ${(q.expected_key_points || []).join(" · ")}</div>
      <div class="form-group">
        <label>Associate Answer</label>
        <textarea id="tr_ans_${q.id}" rows="2" placeholder="Summarize associate's answer..."></textarea>
      </div>
      <div class="form-group" style="max-width:180px;">
        <label>Trainer Score (0-100)</label>
        <input id="tr_score_${q.id}" type="number" min="0" max="100" value="80" />
      </div>
    </div>
  `).join("") + `
    <div class="form-group">
      <label>Overall Trainer Notes</label>
      <textarea id="tr_notes" rows="2" placeholder="Communication, depth, areas to improve..."></textarea>
    </div>
    <button class="btn btn-success" onclick="submitTrainerInterview()">Submit Evaluation &amp; Generate AI Feedback</button>
  `;
}

async function submitTrainerInterview() {
  const associateId = Number(document.getElementById("trainer-associate-select").value);
  const trainerNotes = document.getElementById("tr_notes").value;
  const statusEl = document.getElementById("trainer-status");

  const responses = currentTrainerQuestions.map(q => ({
    question_id: q.id,
    answer: document.getElementById(`tr_ans_${q.id}`).value || "Answered verbally",
    trainer_score: Number(document.getElementById(`tr_score_${q.id}`).value || 0)
  }));

  statusEl.innerHTML = `<span class="badge badge-info">Saving evaluation &amp; generating AI feedback...</span>`;
  const res = await fetch("/trainer/interview/submit", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ associate_id: associateId, responses, trainer_notes: trainerNotes })
  });
  const data = await res.json();
  if (!res.ok) {
    statusEl.innerHTML = `<span class="badge badge-danger">${data.error}</span>`;
    return;
  }

  const badgeClass = data.readiness.status === "Ready" ? "badge-success" : "badge-warning";
  statusEl.innerHTML = `
    <div class="list-item">
      <strong>Interview Score: ${data.score}%</strong>
      <span class="badge ${badgeClass}">${data.readiness.status}</span>
      <span class="badge badge-purple">${data.provider}</span>
      <p style="margin-top:8px;">${data.ai_feedback}</p>
    </div>
  `;
}
