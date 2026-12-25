document.addEventListener("DOMContentLoaded", () => {
  // Sticky header border on scroll
  const header = document.getElementById("site-header");
  if (header) {
    const syncHeader = () => {
      header.classList.toggle("is-scrolled", window.scrollY > 8);
    };
    syncHeader();
    window.addEventListener("scroll", syncHeader, { passive: true });
  }

  // Mobile navigation toggle
  const navToggle = document.getElementById("nav-toggle");
  const mobileMenu = document.getElementById("mobile-menu");
  if (navToggle && mobileMenu) {
    navToggle.addEventListener("click", () => {
      const expanded = navToggle.getAttribute("aria-expanded") === "true";
      navToggle.setAttribute("aria-expanded", String(!expanded));
      mobileMenu.hidden = expanded;
    });

    mobileMenu.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => {
        navToggle.setAttribute("aria-expanded", "false");
        mobileMenu.hidden = true;
      });
    });
  }

  // Hero preview tabs (Notes Library / Mock Test Sample)
  const previewTabs = document.querySelectorAll("[data-preview-tab]");
  const panels = {
    notes: document.getElementById("panel-notes"),
    quiz: document.getElementById("panel-quiz"),
  };

  previewTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const target = tab.getAttribute("data-preview-tab");
      previewTabs.forEach((btn) => {
        const active = btn === tab;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-selected", String(active));
      });
      Object.entries(panels).forEach(([key, panel]) => {
        if (panel) panel.hidden = key !== target;
      });
    });
  });

  // Interactive sample note selector
  const noteRows = document.querySelectorAll(".note-row");
  const detailTitle = document.getElementById("note-detail-title");
  const detailMeta = document.getElementById("note-detail-meta");
  const detailExcerpt = document.getElementById("note-detail-excerpt");

  noteRows.forEach((row) => {
    row.addEventListener("click", () => {
      noteRows.forEach((item) => item.classList.remove("is-selected"));
      row.classList.add("is-selected");
      if (detailTitle) detailTitle.textContent = row.dataset.noteTitle || "";
      if (detailMeta) detailMeta.textContent = row.dataset.noteMeta || "";
      if (detailExcerpt) detailExcerpt.textContent = row.dataset.noteExcerpt || "";
    });
  });

  // Interactive sample mock test question
  const quizOptions = document.querySelectorAll("#sample-quiz-options .quiz-option");
  const quizFeedback = document.getElementById("sample-quiz-feedback");

  quizOptions.forEach((option) => {
    option.addEventListener("click", () => {
      const isCorrect = option.dataset.correct === "true";

      quizOptions.forEach((btn) => {
        btn.classList.remove("is-correct", "is-wrong");
        if (btn.dataset.correct === "true") {
          btn.classList.add("is-correct");
        }
      });

      if (!isCorrect) {
        option.classList.add("is-wrong");
      }

      if (quizFeedback) {
        quizFeedback.hidden = false;
        quizFeedback.classList.remove("is-correct", "is-wrong");
        quizFeedback.classList.add(isCorrect ? "is-correct" : "is-wrong");
        quizFeedback.textContent = isCorrect
          ? "Correct! Aqueous humor primarily drains through the trabecular meshwork into the Canal of Schlemm at the anterior chamber angle."
          : "Not quite. Option B (Trabecular Meshwork & Canal of Schlemm) is the primary outflow pathway for aqueous humor.";
      }
    });
  });

  // Stateless timed mock test runner (zero database writes)
  const quizDataEl = document.getElementById("exam-buddy-quiz-data");
  const runnerContainer = document.getElementById("runner-questions");
  const submitBtn = document.getElementById("runner-submit-btn");
  const resultBox = document.getElementById("runner-result");
  const timerBox = document.getElementById("runner-timer");
  const timerText = document.getElementById("runner-timer-text");

  if (quizDataEl && runnerContainer) {
    const payload = JSON.parse(quizDataEl.textContent || "{}");
    const questions = Array.isArray(payload.questions) ? payload.questions : [];
    const answers = {};
    let submitted = false;
    let remainingSeconds = Math.max(60, (Number(payload.duration_minutes) || 15) * 60);
    let timerHandle = null;

    const formatTime = (secs) => {
      const m = Math.floor(secs / 60);
      const s = secs % 60;
      return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    };

    const renderQuestions = () => {
      runnerContainer.innerHTML = "";
      questions.forEach((q, idx) => {
        const card = document.createElement("article");
        card.className = "runner-q-card";
        card.dataset.qIndex = String(idx);

        const meta = document.createElement("div");
        meta.className = "runner-q-meta";
        meta.textContent = `QUESTION ${idx + 1} OF ${questions.length}`;
        card.appendChild(meta);

        const prompt = document.createElement("p");
        prompt.className = "runner-q-prompt";
        prompt.textContent = q.prompt;
        card.appendChild(prompt);

        const optsWrap = document.createElement("div");
        optsWrap.className = "runner-options";

        ["A", "B", "C", "D"].forEach((key) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "runner-option";
          btn.dataset.key = key;

          const keySpan = document.createElement("span");
          keySpan.className = "opt-key";
          keySpan.textContent = key;

          const valSpan = document.createElement("span");
          valSpan.textContent = (q.options && q.options[key]) || "";

          btn.appendChild(keySpan);
          btn.appendChild(valSpan);

          btn.addEventListener("click", () => {
            if (submitted) return;
            answers[idx] = key;
            optsWrap.querySelectorAll(".runner-option").forEach((el) => {
              el.classList.toggle("is-selected", el === btn);
            });
          });

          optsWrap.appendChild(btn);
        });

        card.appendChild(optsWrap);

        const explanation = document.createElement("div");
        explanation.className = "runner-explanation";
        explanation.hidden = true;
        card.appendChild(explanation);

        runnerContainer.appendChild(card);
      });
    };

    const gradeTest = () => {
      if (submitted) return;
      submitted = true;
      if (timerHandle) window.clearInterval(timerHandle);

      let correctCount = 0;
      questions.forEach((q, idx) => {
        const picked = answers[idx] || "";
        const isCorrect = picked === q.correct_option;
        if (isCorrect) correctCount += 1;

        const card = runnerContainer.querySelector(`[data-q-index="${idx}"]`);
        if (!card) return;

        card.querySelectorAll(".runner-option").forEach((btn) => {
          btn.disabled = true;
          btn.classList.remove("is-selected");
          if (btn.dataset.key === q.correct_option) {
            btn.classList.add("is-correct");
          } else if (btn.dataset.key === picked && !isCorrect) {
            btn.classList.add("is-wrong");
          }
        });

        const exp = card.querySelector(".runner-explanation");
        if (exp) {
          exp.hidden = false;
          const prefix = isCorrect
            ? "Correct."
            : picked
              ? `Incorrect (you chose ${picked}, correct answer is ${q.correct_option}).`
              : `Unanswered (correct answer is ${q.correct_option}).`;
          exp.textContent = q.explanation ? `${prefix} ${q.explanation}` : prefix;
        }
      });

      const pct = questions.length ? Math.round((correctCount / questions.length) * 100) : 0;
      if (resultBox) {
        resultBox.hidden = false;
        resultBox.innerHTML = "";

        const textWrap = document.createElement("div");
        const heading = document.createElement("h2");
        heading.textContent = `Score: ${correctCount} / ${questions.length} (${pct}%)`;
        const sub = document.createElement("p");
        sub.textContent = "Graded locally in your browser — no responses stored.";
        textWrap.appendChild(heading);
        textWrap.appendChild(sub);

        const retryBtn = document.createElement("button");
        retryBtn.type = "button";
        retryBtn.className = "btn btn-light";
        retryBtn.textContent = "Retake Test";
        retryBtn.addEventListener("click", () => window.location.reload());

        resultBox.appendChild(textWrap);
        resultBox.appendChild(retryBtn);
        resultBox.scrollIntoView({ behavior: "smooth", block: "center" });
      }

      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Submitted";
      }
    };

    renderQuestions();
    if (timerText) timerText.textContent = formatTime(remainingSeconds);

    timerHandle = window.setInterval(() => {
      remainingSeconds -= 1;
      if (timerText) timerText.textContent = formatTime(Math.max(0, remainingSeconds));
      if (timerBox && remainingSeconds <= 60) timerBox.classList.add("is-urgent");
      if (remainingSeconds <= 0) gradeTest();
    }, 1000);

    if (submitBtn) {
      submitBtn.addEventListener("click", gradeTest);
    }
  }

  // Admin Portal upload dropzone file preview
  const dropzone = document.getElementById("upload-dropzone");
  const fileInput = document.getElementById("upload-file-input");
  const fileList = document.getElementById("dropzone-file-list");

  if (dropzone && fileInput && fileList) {
    const renderSelectedFiles = () => {
      const files = Array.from(fileInput.files || []);
      fileList.innerHTML = "";
      if (!files.length) {
        fileList.hidden = true;
        return;
      }
      files.forEach((file) => {
        const li = document.createElement("li");
        const sizeKb = (file.size / 1024).toFixed(file.size > 1024 * 1024 ? 0 : 1);
        const unit = file.size > 1024 * 1024 ? "MB" : "KB";
        const displaySize = file.size > 1024 * 1024 ? (file.size / (1024 * 1024)).toFixed(2) : sizeKb;
        li.textContent = `${file.name} (${displaySize} ${unit})`;
        fileList.appendChild(li);
      });
      fileList.hidden = false;
    };

    fileInput.addEventListener("change", renderSelectedFiles);
    ["dragenter", "dragover"].forEach((evtName) => {
      dropzone.addEventListener(evtName, () => dropzone.classList.add("is-dragover"));
    });
    ["dragleave", "drop"].forEach((evtName) => {
      dropzone.addEventListener(evtName, () => dropzone.classList.remove("is-dragover"));
    });
  }

  // Admin Portal Rename / Replace modals
  const renameDialog = document.getElementById("rename-dialog");
  const renameIdInput = document.getElementById("rename-file-id");
  const renameNameInput = document.getElementById("rename-new-name");
  const replaceDialog = document.getElementById("replace-dialog");
  const replaceIdInput = document.getElementById("replace-file-id");
  const replaceNameInput = document.getElementById("replace-keep-name");

  document.querySelectorAll("[data-open-rename]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!renameDialog || !renameIdInput || !renameNameInput) return;
      renameIdInput.value = btn.dataset.fileId || "";
      renameNameInput.value = btn.dataset.fileName || "";
      renameDialog.showModal();
      renameNameInput.focus();
      renameNameInput.select();
    });
  });

  document.querySelectorAll("[data-open-replace]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!replaceDialog || !replaceIdInput || !replaceNameInput) return;
      replaceIdInput.value = btn.dataset.fileId || "";
      replaceNameInput.value = btn.dataset.fileName || "";
      replaceDialog.showModal();
    });
  });

  document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dialog = btn.closest("dialog");
      if (dialog) dialog.close();
    });
  });

  // Coverage table "Upload here" quick action -> preselect folder & scroll to upload form
  const uploadSelect = document.getElementById("upload-folder-select");
  const uploadSection = document.getElementById("upload-section");
  document.querySelectorAll("[data-select-upload-folder]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const folderId = btn.getAttribute("data-select-upload-folder") || "";
      if (uploadSelect && folderId) {
        uploadSelect.value = folderId;
        uploadSelect.focus();
      }
      if (uploadSection) {
        uploadSection.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
  });
});
