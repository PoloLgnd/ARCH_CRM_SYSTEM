document.addEventListener("DOMContentLoaded", () => {
    // 1. Мобильное меню сайдбара + закрытие по клику на затемнение / ссылку / Escape
    const toggleBtn = document.getElementById("sidebarToggle");
    const sidebar = document.getElementById("appSidebar");
    const backdrop = document.getElementById("sidebarBackdrop");
    if (toggleBtn && sidebar) {
        const closeSidebar = () => {
            sidebar.classList.remove("open");
            if (backdrop) backdrop.classList.remove("show");
        };
        toggleBtn.addEventListener("click", () => {
            const isOpen = sidebar.classList.toggle("open");
            if (backdrop) backdrop.classList.toggle("show", isOpen);
        });
        if (backdrop) {
            backdrop.addEventListener("click", closeSidebar);
        }
        sidebar.querySelectorAll(".sidebar-link").forEach((link) => {
            link.addEventListener("click", closeSidebar);
        });
        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && sidebar.classList.contains("open")) {
                closeSidebar();
            }
        });
    }

    // 2. Всплывающие уведомления (Toast) для мгновенной обратной связи
    window.showCrmToast = function (message, variant = "primary") {
        let container = document.getElementById("crmToastContainer");
        if (!container) {
            container = document.createElement("div");
            container.id = "crmToastContainer";
            container.className = "toast-container position-fixed bottom-0 end-0 p-3";
            container.style.zIndex = "2600";
            document.body.appendChild(container);
        }
        const bgClass = {
            success: "text-bg-success",
            warning: "text-bg-warning",
            danger: "text-bg-danger",
            info: "text-bg-info",
            primary: "text-bg-primary",
        }[variant] || "text-bg-dark";

        const toastEl = document.createElement("div");
        toastEl.className = `toast align-items-center ${bgClass} border-0 shadow`;
        toastEl.setAttribute("role", "alert");
        toastEl.innerHTML = `
            <div class="d-flex">
                <div class="toast-body small fw-medium"></div>
                <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button>
            </div>
        `;
        toastEl.querySelector(".toast-body").textContent = message;
        container.appendChild(toastEl);
        const toast = new bootstrap.Toast(toastEl, { delay: 3200 });
        toast.show();
        toastEl.addEventListener("hidden.bs.toast", () => toastEl.remove());
    };

    // 3. Двусторонняя синхронизация «Ползунок прогресса <-> Статус задачи» и динамическая заливка ползунка
    function getProgressFillColor(val) {
        if (val >= 100) return "#16a34a"; // Зелёный (100%)
        if (val <= 0) return "#64748b";   // Серый (0%)
        if (val < 35) return "#f59e0b";   // Янтарный (1–34%)
        return "#2563eb";                 // Синий (35–99%)
    }

    function syncProgressRangeVisual(rangeEl, rawVal, labelEl = null) {
        if (!rangeEl) return;
        const val = Math.max(0, Math.min(100, parseInt(rawVal, 10) || 0));
        const color = getProgressFillColor(val);
        rangeEl.value = String(val);
        rangeEl.style.setProperty("--progress-pct", val + "%");
        rangeEl.style.setProperty("--progress-fill-color", color);
        if (labelEl) {
            labelEl.textContent = val + "%";
            labelEl.style.color = color;
        }
    }
    window.syncProgressRangeVisual = syncProgressRangeVisual;

    function updateProgressBadgeStyle(badgeEl, val) {
        if (!badgeEl) return;
        badgeEl.textContent = val + "%";
        badgeEl.classList.remove("bg-secondary", "bg-primary", "bg-success", "bg-warning", "text-dark");
        if (val >= 100) {
            badgeEl.classList.add("bg-success");
        } else if (val <= 0) {
            badgeEl.classList.add("bg-secondary");
        } else if (val < 35) {
            badgeEl.classList.add("bg-warning", "text-dark");
        } else {
            badgeEl.classList.add("bg-primary");
        }
    }

    // Инициализируем визуальную заливку всех ползунков прогресса на странице
    document.querySelectorAll(".crm-progress-range").forEach((rangeEl) => {
        const inlineRow = rangeEl.closest("td, .d-flex");
        const labelEl = inlineRow ? inlineRow.querySelector(".js-inline-progress-label") : null;
        syncProgressRangeVisual(rangeEl, rangeEl.value, labelEl);
    });

    document.querySelectorAll(".js-task-form").forEach((form) => {
        const rangeInput = form.querySelector(".js-task-progress-range");
        const statusSelect = form.querySelector(".js-task-status-select");
        const valueBadge = form.querySelector(".js-progress-value");
        const presetBtns = form.querySelectorAll(".js-progress-preset");

        if (!rangeInput) return;
        syncProgressRangeVisual(rangeInput, rangeInput.value, null);
        updateProgressBadgeStyle(valueBadge, parseInt(rangeInput.value, 10) || 0);

        const syncFromProgress = (rawVal) => {
            const val = Math.max(0, Math.min(100, parseInt(rawVal, 10) || 0));
            syncProgressRangeVisual(rangeInput, val, null);
            updateProgressBadgeStyle(valueBadge, val);

            if (statusSelect) {
                const curStatus = statusSelect.value;
                if (val === 100) {
                    if (curStatus !== "review") {
                        statusSelect.value = "done";
                    }
                } else if (val === 0) {
                    if (curStatus === "done") {
                        statusSelect.value = "new";
                    }
                } else {
                    // 1..99%
                    if (curStatus === "new" || curStatus === "done") {
                        statusSelect.value = "in_progress";
                    }
                }
            }
        };

        // Мгновенное обновление при движении ползунка (input + change)
        rangeInput.addEventListener("input", () => syncFromProgress(rangeInput.value));
        rangeInput.addEventListener("change", () => syncFromProgress(rangeInput.value));

        // Быстрые кнопки пресетов (0%, 25%, 50%, 75%, 100%)
        presetBtns.forEach((btn) => {
            btn.addEventListener("click", () => {
                syncFromProgress(btn.dataset.val);
            });
        });

        // Обратная синхронизация: при смене статуса подстраиваем ползунок
        if (statusSelect) {
            statusSelect.addEventListener("change", () => {
                const st = statusSelect.value;
                const curProg = parseInt(rangeInput.value, 10) || 0;
                if (st === "done") {
                    syncProgressRangeVisual(rangeInput, 100, null);
                    updateProgressBadgeStyle(valueBadge, 100);
                } else if (st === "new") {
                    syncProgressRangeVisual(rangeInput, 0, null);
                    updateProgressBadgeStyle(valueBadge, 0);
                } else if (st === "in_progress") {
                    if (curProg === 0) {
                        syncProgressRangeVisual(rangeInput, 15, null);
                        updateProgressBadgeStyle(valueBadge, 15);
                    } else if (curProg === 100) {
                        syncProgressRangeVisual(rangeInput, 75, null);
                        updateProgressBadgeStyle(valueBadge, 75);
                    }
                } else if (st === "review") {
                    if (curProg === 0 || curProg === 100) {
                        syncProgressRangeVisual(rangeInput, 90, null);
                        updateProgressBadgeStyle(valueBadge, 90);
                    }
                }
            });
        }
    });

    // 4. Валидация пар дат (дата окончания не может быть раньше даты начала)
    document.querySelectorAll("form").forEach((form) => {
        const startDate = form.querySelector('input[type="date"][name="start_date"]');
        const endDate = form.querySelector('input[type="date"][name="due_date"], input[type="date"][name="end_date"]');
        if (startDate && endDate) {
            const syncDates = () => {
                if (!startDate.value) return;
                endDate.min = startDate.value;
                if (endDate.value && endDate.value < startDate.value) {
                    endDate.value = startDate.value;
                }
            };
            syncDates();
            startDate.addEventListener("change", syncDates);
        }

        const startDt = form.querySelector('input[type="datetime-local"][name="start_datetime"]');
        const endDt = form.querySelector('input[type="datetime-local"][name="end_datetime"]');
        if (startDt && endDt) {
            const syncDateTimes = () => {
                if (!startDt.value) return;
                endDt.min = startDt.value;
                if (endDt.value && endDt.value < startDt.value) {
                    endDt.value = startDt.value;
                }
            };
            syncDateTimes();
            startDt.addEventListener("change", syncDateTimes);
        }
    });

    // 5. Поиск и счётчик выбранных участников в чекбокс-пикере проектов
    document.querySelectorAll(".js-member-picker").forEach((picker) => {
        const searchInput = picker.querySelector(".js-member-search");
        const countBadge = picker.querySelector(".js-member-count");
        const items = picker.querySelectorAll(".js-member-item");

        const refreshCount = () => {
            if (!countBadge) return;
            const checked = picker.querySelectorAll('input[type="checkbox"]:checked').length;
            countBadge.textContent = checked + " выбр.";
        };

        picker.addEventListener("change", refreshCount);
        refreshCount();

        if (searchInput) {
            searchInput.addEventListener("input", () => {
                const q = searchInput.value.trim().toLowerCase();
                items.forEach((item) => {
                    const hay = (item.dataset.search || "").toLowerCase();
                    item.classList.toggle("d-none", Boolean(q) && !hay.includes(q));
                });
            });
        }
    });

    // 6. Пересчёт счётчиков задач и часов в колонках Канбана
    function refreshKanbanCounters() {
        document.querySelectorAll(".kanban-col").forEach((col) => {
            const countBadge = col.querySelector(".col-count");
            const hoursBadge = col.querySelector(".col-hours");
            const colCards = col.querySelectorAll(".kanban-card");
            let totalHours = 0;
            colCards.forEach((c) => {
                totalHours += parseFloat(c.dataset.hours || "0");
            });
            if (countBadge) countBadge.textContent = colCards.length;
            if (hoursBadge) hoursBadge.textContent = Math.round(totalHours) + "ч";
        });
    }

    // 7. Drag & Drop и клик по карточке для Канбан-доски с синхронизацией единого окна задачи
    const cards = document.querySelectorAll(".kanban-card");
    const zones = document.querySelectorAll(".kanban-dropzone");
    const kanbanBoard = document.querySelector(".kanban-board");
    let draggedCard = null;
    let wasKanbanDragging = false;

    cards.forEach((card) => {
        card.addEventListener("dragstart", () => {
            draggedCard = card;
            wasKanbanDragging = true;
            setTimeout(() => card.classList.add("opacity-50"), 0);
        });
        card.addEventListener("dragend", () => {
            card.classList.remove("opacity-50");
            draggedCard = null;
            setTimeout(() => { wasKanbanDragging = false; }, 60);
        });
    });

    if (kanbanBoard) {
        kanbanBoard.addEventListener("click", (e) => {
            if (wasKanbanDragging) return;
            if (e.target.closest("button, a, input, select, textarea, [data-open-task], [data-open-collab-task]")) {
                return;
            }
            const card = e.target.closest(".kanban-card");
            if (card && card.dataset.taskId && typeof window.openTaskModal === "function") {
                window.openTaskModal(card.dataset.taskId);
            }
        });
    }

    zones.forEach((zone) => {
        zone.addEventListener("dragover", (e) => {
            e.preventDefault();
            zone.classList.add("drag-over");
        });
        zone.addEventListener("dragleave", () => {
            zone.classList.remove("drag-over");
        });
        zone.addEventListener("drop", async (e) => {
            e.preventDefault();
            zone.classList.remove("drag-over");
            if (!draggedCard) return;

            await moveKanbanTaskCard(draggedCard, zone.dataset.status);
        });
    });

    async function moveKanbanTaskCard(cardRef, newStatus, selectEl = null) {
        if (!cardRef || !newStatus) return;
        const taskId = cardRef.dataset.taskId;
        const targetZone = document.querySelector(`.kanban-dropzone[data-status="${newStatus}"]`);
        if (targetZone) {
            targetZone.appendChild(cardRef);
        }
        refreshKanbanCounters();

        try {
            const resp = await fetch(`/api/tasks/${taskId}/status`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                credentials: "same-origin",
                body: JSON.stringify({ status: newStatus }),
            });
            if (resp.ok) {
                const data = await resp.json();
                const progBar = cardRef.querySelector(".progress-bar");
                const progLabel = cardRef.querySelector(".js-card-progress");
                const cardSelect = cardRef.querySelector(".js-kanban-status-select");
                if (progBar && typeof data.progress === "number") {
                    progBar.style.width = data.progress + "%";
                    progBar.classList.toggle("bg-success", data.status === "done");
                }
                if (progLabel && typeof data.progress === "number") {
                    progLabel.textContent = data.progress + "%";
                }
                if (cardSelect && data.status) {
                    cardSelect.value = data.status;
                    cardSelect.dataset.prevStatus = data.status;
                }

                // Синхронизируем открытое единое окно задачи, если оно открыто для этой задачи
                if (typeof window.syncActiveTaskModal === "function") {
                    window.syncActiveTaskModal({
                        id: Number(taskId),
                        status: data.status,
                        status_label: data.status_label,
                        status_badge: data.status_badge,
                        progress: data.progress,
                        is_blocked: data.is_blocked,
                    });
                }

                refreshKanbanCounters();
                if (data.is_blocked && data.status === "done") {
                    window.showCrmToast(
                        `Задача #${taskId} завершена, но у неё есть незавершённая предшествующая задача.`,
                        "warning"
                    );
                } else {
                    window.showCrmToast(
                        `Задача #${taskId}: ${data.status_label} (${data.progress}%)`,
                        "success"
                    );
                }
            } else if (selectEl && selectEl.dataset.prevStatus) {
                selectEl.value = selectEl.dataset.prevStatus;
            }
        } catch (err) {
            if (selectEl && selectEl.dataset.prevStatus) {
                selectEl.value = selectEl.dataset.prevStatus;
            }
            console.error("Ошибка обновления статуса задачи:", err);
            window.showCrmToast("Не удалось обновить статус задачи.", "danger");
        }
    }

    if (kanbanBoard) {
        kanbanBoard.addEventListener("change", (e) => {
            const sel = e.target.closest(".js-kanban-status-select");
            if (!sel) return;
            const card = sel.closest(".kanban-card");
            if (!card) return;
            moveKanbanTaskCard(card, sel.value, sel);
        });
    }

    // 8. Синхронизация единого окна задачи (если оно открыто) и таблицы
    function syncHiddenTaskModal(taskData) {
        if (typeof window.syncActiveTaskModal === "function") {
            window.syncActiveTaskModal(taskData);
        }
    }

    function applyTaskDataToInlineRow(row, taskData) {
        if (!row || !taskData) return;

        // Название
        const titleDisplay = row.querySelector(".js-inline-title-display");
        const titleInput = row.querySelector(".js-inline-title-input");
        if (titleDisplay && typeof taskData.title === "string") {
            titleDisplay.textContent = taskData.title;
        }
        if (titleInput && typeof taskData.title === "string") {
            titleInput.value = taskData.title;
            titleInput.dataset.prevValue = taskData.title;
        }

        // Бейдж блокировки
        const blockedBadge = row.querySelector(".js-blocked-badge");
        if (blockedBadge && typeof taskData.is_blocked === "boolean") {
            blockedBadge.classList.toggle("d-none", !taskData.is_blocked);
        }

        // Проект и ссылка на проект
        const projSelect = row.querySelector('.js-inline-field[data-field="project_id"]');
        const projLink = row.querySelector(".js-inline-project-link");
        if (projSelect && taskData.project_id !== undefined) {
            const valStr = String(taskData.project_id || "");
            projSelect.value = valStr;
            projSelect.dataset.prevValue = valStr;
            if (projLink) {
                if (valStr) {
                    projLink.href = "/projects/" + encodeURIComponent(valStr);
                    projLink.classList.remove("d-none");
                } else {
                    projLink.href = "#";
                    projLink.classList.add("d-none");
                }
            }
        }

        // Исполнитель и аватар
        const assigneeSelect = row.querySelector('.js-inline-field[data-field="assignee_id"]');
        const avatarEl = row.querySelector(".js-inline-avatar");
        if (assigneeSelect && taskData.assignee_id) {
            assigneeSelect.value = String(taskData.assignee_id);
            assigneeSelect.dataset.prevValue = String(taskData.assignee_id);
            const selectedOpt = assigneeSelect.options[assigneeSelect.selectedIndex];
            if (selectedOpt) {
                if (taskData.assignee_initials) selectedOpt.dataset.initials = taskData.assignee_initials;
                if (taskData.assignee_avatar_bg) selectedOpt.dataset.avatarBg = taskData.assignee_avatar_bg;
                if (taskData.assignee_avatar_fg) selectedOpt.dataset.avatarFg = taskData.assignee_avatar_fg;
            }
            syncAvatarSelectUI(assigneeSelect);
        }
        if (avatarEl && taskData.assignee_initials) {
            avatarEl.textContent = taskData.assignee_initials;
        }

        // Приоритет
        const prioSelect = row.querySelector(".js-inline-priority");
        if (prioSelect && taskData.priority) {
            prioSelect.value = taskData.priority;
            prioSelect.dataset.prevValue = taskData.priority;
            prioSelect.classList.remove("priority-low", "priority-medium", "priority-high", "priority-critical");
            prioSelect.classList.add("priority-" + taskData.priority);
        }

        // Статус
        const statusSelect = row.querySelector(".js-inline-status");
        if (statusSelect && taskData.status) {
            statusSelect.value = taskData.status;
            statusSelect.dataset.prevValue = taskData.status;
            statusSelect.classList.remove("status-new", "status-in_progress", "status-review", "status-done");
            statusSelect.classList.add("status-" + taskData.status);
        }

        // Прогресс
        const progRange = row.querySelector(".js-inline-progress");
        const progLabel = row.querySelector(".js-inline-progress-label");
        if (progRange && typeof taskData.progress === "number") {
            progRange.dataset.prevValue = String(taskData.progress);
            syncProgressRangeVisual(progRange, taskData.progress, progLabel);
        } else if (progLabel && typeof taskData.progress === "number") {
            progLabel.textContent = taskData.progress + "%";
        }

        // Даты: Начало проекта и Конец проекта
        const startInput = row.querySelector('.js-inline-date[data-field="start_date"]');
        const dueInput = row.querySelector('.js-inline-date[data-field="due_date"]');
        if (startInput && taskData.start_date) {
            startInput.value = taskData.start_date;
            startInput.dataset.prevValue = taskData.start_date;
        }
        if (dueInput && taskData.due_date) {
            if (taskData.start_date) {
                dueInput.min = taskData.start_date;
            }
            dueInput.value = taskData.due_date;
            dueInput.dataset.prevValue = taskData.due_date;
            dueInput.classList.toggle("is-overdue", Boolean(taskData.is_overdue));
        }

        if (typeof window.syncTaskCollabCounters === "function") {
            window.syncTaskCollabCounters(taskData);
        }
        syncHiddenTaskModal(taskData);
    }

    function flashInlineRowSaved(row) {
        if (!row) return;
        row.classList.remove("inline-row-saved");
        void row.offsetWidth;
        row.classList.add("inline-row-saved");
    }

    async function patchInlineTask(row, payload, onRevert) {
        const taskId = row.dataset.taskId;
        if (!taskId) return;

        row.classList.add("inline-row-saving");
        try {
            const resp = await fetch(`/api/tasks/${encodeURIComponent(taskId)}`, {
                method: "PATCH",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const data = await resp.json();
            row.classList.remove("inline-row-saving");

            if (!resp.ok || !data.ok) {
                if (typeof onRevert === "function") onRevert();
                window.showCrmToast(data.error || "Не удалось сохранить изменения.", "danger");
                return;
            }

            applyTaskDataToInlineRow(row, data.task);
            flashInlineRowSaved(row);

            if (Array.isArray(data.related_tasks)) {
                data.related_tasks.forEach((rt) => {
                    const relRow = document.querySelector(`.js-inline-task-row[data-task-id="${rt.id}"]`);
                    if (relRow) {
                        applyTaskDataToInlineRow(relRow, rt);
                        flashInlineRowSaved(relRow);
                    } else {
                        syncHiddenTaskModal(rt);
                    }
                });
            }

            const cascadedCount = Array.isArray(data.cascaded_ids) ? data.cascaded_ids.length : 0;
            const suffix = cascadedCount > 0 ? ` (каскадно сдвинуто задач: ${cascadedCount})` : "";
            window.showCrmToast(`Задача #${taskId} обновлена${suffix}`, "success");
        } catch (err) {
            row.classList.remove("inline-row-saving");
            if (typeof onRevert === "function") onRevert();
            console.error("Ошибка inline-обновления задачи:", err);
            window.showCrmToast("Ошибка сети при сохранении задачи.", "danger");
        }
    }

    document.querySelectorAll(".js-inline-task-row").forEach((row) => {
        // А. Открытие единого окна задачи с клавиатуры по названию
        const titleDisplay = row.querySelector(".js-inline-title-display");
        if (titleDisplay) {
            titleDisplay.addEventListener("keydown", (e) => {
                if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    const tid = row.dataset.taskId;
                    if (tid && typeof window.openTaskModal === "function") {
                        window.openTaskModal(tid);
                    }
                }
            });
        }

        // Б. Селекты: проект, исполнитель, приоритет, статус
        row.querySelectorAll(".js-inline-field").forEach((sel) => {
            sel.dataset.prevValue = sel.value;
            sel.addEventListener("change", () => {
                const field = sel.dataset.field;
                const prevVal = sel.dataset.prevValue;
                const newVal = sel.value;
                if (!field || newVal === prevVal) return;

                // Мгновенное визуальное обновление классов/аватара до ответа сервера
                if (field === "priority") {
                    sel.classList.remove("priority-low", "priority-medium", "priority-high", "priority-critical");
                    sel.classList.add("priority-" + newVal);
                } else if (field === "status") {
                    sel.classList.remove("status-new", "status-in_progress", "status-review", "status-done");
                    sel.classList.add("status-" + newVal);
                } else if (field === "assignee_id") {
                    const opt = sel.options[sel.selectedIndex];
                    const avatarEl = row.querySelector(".js-inline-avatar");
                    if (opt && avatarEl && opt.dataset.initials) {
                        avatarEl.textContent = opt.dataset.initials;
                    }
                }

                patchInlineTask(row, { [field]: newVal }, () => {
                    sel.value = prevVal;
                    if (field === "assignee_id") {
                        syncAvatarSelectUI(sel);
                    }
                });
            });
        });

        // В. Ползунок прогресса
        const progRange = row.querySelector(".js-inline-progress");
        const progLabel = row.querySelector(".js-inline-progress-label");
        if (progRange) {
            progRange.dataset.prevValue = progRange.value;
            syncProgressRangeVisual(progRange, progRange.value, progLabel);
            progRange.addEventListener("input", () => {
                syncProgressRangeVisual(progRange, progRange.value, progLabel);
            });
            progRange.addEventListener("change", () => {
                const prevVal = progRange.dataset.prevValue;
                const newVal = parseInt(progRange.value, 10) || 0;
                syncProgressRangeVisual(progRange, newVal, progLabel);
                if (String(newVal) === prevVal) return;

                patchInlineTask(row, { progress: newVal }, () => {
                    syncProgressRangeVisual(progRange, prevVal, progLabel);
                });
            });
        }

        // Г. Даты: Начало проекта (start_date) и Конец проекта (due_date)
        const startInput = row.querySelector('.js-inline-date[data-field="start_date"]');
        const dueInput = row.querySelector('.js-inline-date[data-field="due_date"]');
        if (startInput) startInput.dataset.prevValue = startInput.value;
        if (dueInput) dueInput.dataset.prevValue = dueInput.value;

        if (startInput) {
            startInput.addEventListener("change", () => {
                const prevStart = startInput.dataset.prevValue;
                const newStart = startInput.value;
                if (!newStart) {
                    startInput.value = prevStart;
                    return;
                }
                if (newStart === prevStart) return;

                const payload = { start_date: newStart };
                const prevDue = dueInput ? dueInput.dataset.prevValue : null;
                if (dueInput) {
                    dueInput.min = newStart;
                    if (dueInput.value && dueInput.value < newStart) {
                        dueInput.value = newStart;
                        payload.due_date = newStart;
                    }
                }

                patchInlineTask(row, payload, () => {
                    startInput.value = prevStart;
                    if (dueInput && prevDue) {
                        dueInput.min = prevStart;
                        dueInput.value = prevDue;
                    }
                });
            });
        }

        if (dueInput) {
            dueInput.addEventListener("change", () => {
                const prevDue = dueInput.dataset.prevValue;
                const newDue = dueInput.value;
                if (!newDue) {
                    dueInput.value = prevDue;
                    return;
                }
                if (startInput && startInput.value && newDue < startInput.value) {
                    window.showCrmToast("Конец проекта не может быть раньше начала проекта.", "warning");
                    dueInput.value = prevDue;
                    return;
                }
                if (newDue === prevDue) return;

                patchInlineTask(row, { due_date: newDue }, () => {
                    dueInput.value = prevDue;
                });
            });
        }
    });

    // 10. Кастомные выпадающие списки выбора исполнителей/руководителей с аватарками (.js-avatar-select)
    let activeAvatarMenuState = null;

    function closeActiveAvatarMenu(restoreFocus = false) {
        if (!activeAvatarMenuState) return;
        const { menuEl, triggerBtn, cleanup } = activeAvatarMenuState;
        if (typeof cleanup === "function") cleanup();
        if (menuEl && menuEl.parentNode) {
            menuEl.parentNode.removeChild(menuEl);
        }
        if (triggerBtn) {
            triggerBtn.classList.remove("is-open");
            triggerBtn.setAttribute("aria-expanded", "false");
            if (restoreFocus) {
                triggerBtn.focus();
            }
        }
        activeAvatarMenuState = null;
    }

    function createAvatarBadgeEl(opt) {
        const span = document.createElement("span");
        span.className = "avatar-circle";
        if (!opt) {
            span.style.backgroundColor = "#e2e8f0";
            span.style.color = "#475569";
            span.textContent = "?";
            return span;
        }
        const emptyIcon = opt.dataset.emptyIcon;
        if (emptyIcon) {
            span.style.backgroundColor = "#e2e8f0";
            span.style.color = "#475569";
            const icon = document.createElement("i");
            icon.className = `bi ${emptyIcon}`;
            span.appendChild(icon);
            return span;
        }
        const bg = opt.dataset.avatarBg || "#dbeafe";
        const fg = opt.dataset.avatarFg || "#1e40af";
        const text = (opt.textContent || "").trim();
        const initials = opt.dataset.initials || text.slice(0, 2).toUpperCase() || "?";
        span.style.backgroundColor = bg;
        span.style.color = fg;
        span.textContent = initials;
        return span;
    }

    function syncAvatarSelectUI(selectEl) {
        if (!selectEl) return;
        const wrapper = selectEl.nextElementSibling;
        if (!wrapper || !wrapper.classList.contains("crm-avatar-select")) return;
        const valueBox = wrapper.querySelector(".crm-avatar-select-value");
        if (!valueBox) return;

        const selectedOpt = selectEl.options[selectEl.selectedIndex] || selectEl.options[0] || null;
        valueBox.innerHTML = "";
        valueBox.appendChild(createAvatarBadgeEl(selectedOpt));

        const labelSpan = document.createElement("span");
        labelSpan.className = "crm-avatar-select-label";
        labelSpan.textContent = selectedOpt ? selectedOpt.textContent.trim() : "Выберите...";
        valueBox.appendChild(labelSpan);

        if (activeAvatarMenuState && activeAvatarMenuState.selectEl === selectEl) {
            const currentVal = selectEl.value;
            activeAvatarMenuState.menuEl.querySelectorAll(".crm-avatar-select-option").forEach((btn) => {
                const isSel = btn.dataset.value === currentVal;
                btn.classList.toggle("is-selected", isSel);
                btn.setAttribute("aria-selected", isSel ? "true" : "false");
            });
        }
    }
    window.syncAvatarSelectUI = syncAvatarSelectUI;

    function openAvatarMenu(selectEl, triggerBtn) {
        const wasSame = activeAvatarMenuState && activeAvatarMenuState.selectEl === selectEl;
        closeActiveAvatarMenu(false);
        if (wasSame) return;

        const options = Array.from(selectEl.options);
        if (!options.length) return;

        const menuEl = document.createElement("div");
        menuEl.className = "crm-avatar-select-menu";
        menuEl.setAttribute("role", "listbox");

        let searchInput = null;
        if (options.length > 5) {
            const searchWrap = document.createElement("div");
            searchWrap.className = "crm-avatar-select-search-wrap";
            searchInput = document.createElement("input");
            searchInput.type = "text";
            searchInput.className = "crm-avatar-select-search";
            searchInput.placeholder = "Поиск сотрудника...";
            searchInput.setAttribute("aria-label", "Поиск сотрудника");
            searchWrap.appendChild(searchInput);
            menuEl.appendChild(searchWrap);
        }

        const listEl = document.createElement("div");
        listEl.className = "crm-avatar-select-list";

        const emptyNotice = document.createElement("div");
        emptyNotice.className = "crm-avatar-select-empty d-none";
        emptyNotice.textContent = "Сотрудники не найдены";

        const optionButtons = [];
        options.forEach((opt) => {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "crm-avatar-select-option";
            btn.setAttribute("role", "option");
            btn.dataset.value = opt.value;
            const labelText = opt.textContent.trim();
            const subtitleText = (opt.dataset.subtitle || "").trim();
            btn.dataset.search = `${labelText} ${subtitleText}`.toLowerCase();

            if (opt.disabled) {
                btn.disabled = true;
            }
            if (opt.value === selectEl.value) {
                btn.classList.add("is-selected");
                btn.setAttribute("aria-selected", "true");
            } else {
                btn.setAttribute("aria-selected", "false");
            }

            btn.appendChild(createAvatarBadgeEl(opt));

            const infoDiv = document.createElement("div");
            infoDiv.className = "crm-avatar-select-opt-info";

            const nameDiv = document.createElement("div");
            nameDiv.className = "crm-avatar-select-opt-name text-truncate";
            nameDiv.textContent = labelText;
            infoDiv.appendChild(nameDiv);

            if (subtitleText) {
                const subDiv = document.createElement("div");
                subDiv.className = "crm-avatar-select-opt-sub text-truncate";
                subDiv.textContent = subtitleText;
                infoDiv.appendChild(subDiv);
            }

            btn.appendChild(infoDiv);

            if (opt.value === selectEl.value) {
                const checkIcon = document.createElement("i");
                checkIcon.className = "bi bi-check2 text-primary flex-shrink-0";
                btn.appendChild(checkIcon);
            }

            btn.addEventListener("click", (e) => {
                e.preventDefault();
                e.stopPropagation();
                if (opt.disabled) return;
                const prevVal = selectEl.value;
                selectEl.value = opt.value;
                syncAvatarSelectUI(selectEl);
                closeActiveAvatarMenu(true);
                if (selectEl.value !== prevVal) {
                    selectEl.dispatchEvent(new Event("change", { bubbles: true }));
                }
            });

            listEl.appendChild(btn);
            optionButtons.push(btn);
        });

        listEl.appendChild(emptyNotice);
        menuEl.appendChild(listEl);

        const hostContainer = selectEl.closest(".modal") || document.body;
        hostContainer.appendChild(menuEl);

        triggerBtn.classList.add("is-open");
        triggerBtn.setAttribute("aria-expanded", "true");

        const positionMenu = () => {
            const rect = triggerBtn.getBoundingClientRect();
            const menuWidth = Math.min(340, Math.max(265, Math.round(rect.width)));
            menuEl.style.width = `${menuWidth}px`;

            let left = rect.left;
            if (left + menuWidth > window.innerWidth - 12) {
                left = Math.max(12, window.innerWidth - menuWidth - 12);
            }
            menuEl.style.left = `${Math.round(left)}px`;

            const menuHeight = menuEl.offsetHeight || 290;
            const spaceBelow = window.innerHeight - rect.bottom - 8;
            const spaceAbove = rect.top - 8;

            if (spaceBelow >= menuHeight || spaceBelow >= spaceAbove) {
                menuEl.style.top = `${Math.round(rect.bottom + 4)}px`;
                menuEl.style.bottom = "auto";
            } else {
                menuEl.style.top = "auto";
                menuEl.style.bottom = `${Math.round(window.innerHeight - rect.top + 4)}px`;
            }
        };

        positionMenu();

        const selectedBtn = listEl.querySelector(".crm-avatar-select-option.is-selected");
        if (selectedBtn) {
            selectedBtn.scrollIntoView({ block: "nearest" });
        }

        let highlightedIdx = optionButtons.findIndex((b) => b.classList.contains("is-selected"));
        const setHighlight = (nextIdx) => {
            const visibleBtns = optionButtons.filter((b) => !b.classList.contains("d-none") && !b.disabled);
            optionButtons.forEach((b) => b.classList.remove("is-highlighted"));
            if (!visibleBtns.length) {
                highlightedIdx = -1;
                return;
            }
            const bounded = ((nextIdx % visibleBtns.length) + visibleBtns.length) % visibleBtns.length;
            highlightedIdx = bounded;
            visibleBtns[bounded].classList.add("is-highlighted");
            visibleBtns[bounded].scrollIntoView({ block: "nearest" });
        };

        if (searchInput) {
            searchInput.addEventListener("input", () => {
                const q = searchInput.value.trim().toLowerCase();
                let visibleCount = 0;
                optionButtons.forEach((btn) => {
                    const match = !q || btn.dataset.search.includes(q);
                    btn.classList.toggle("d-none", !match);
                    btn.classList.remove("is-highlighted");
                    if (match) visibleCount += 1;
                });
                emptyNotice.classList.toggle("d-none", visibleCount > 0);
                highlightedIdx = -1;
                positionMenu();
            });
            setTimeout(() => searchInput.focus(), 0);
        }

        const onKeyDown = (e) => {
            if (!activeAvatarMenuState || activeAvatarMenuState.menuEl !== menuEl) return;
            const visibleBtns = optionButtons.filter((b) => !b.classList.contains("d-none") && !b.disabled);
            if (e.key === "Escape") {
                e.preventDefault();
                e.stopPropagation();
                closeActiveAvatarMenu(true);
            } else if (e.key === "ArrowDown") {
                e.preventDefault();
                setHighlight(highlightedIdx + 1);
            } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setHighlight(highlightedIdx <= 0 ? visibleBtns.length - 1 : highlightedIdx - 1);
            } else if (e.key === "Enter" && highlightedIdx >= 0 && visibleBtns[highlightedIdx]) {
                e.preventDefault();
                visibleBtns[highlightedIdx].click();
            } else if (e.key === "Tab") {
                closeActiveAvatarMenu(false);
            }
        };

        const onOutsidePointerDown = (e) => {
            if (menuEl.contains(e.target) || triggerBtn.contains(e.target)) return;
            closeActiveAvatarMenu(false);
        };

        const onViewportChange = (e) => {
            if (e && e.target && menuEl.contains(e.target)) return;
            positionMenu();
        };

        document.addEventListener("keydown", onKeyDown, true);
        document.addEventListener("pointerdown", onOutsidePointerDown, true);
        window.addEventListener("resize", onViewportChange);
        window.addEventListener("scroll", onViewportChange, true);

        activeAvatarMenuState = {
            selectEl,
            menuEl,
            triggerBtn,
            cleanup: () => {
                document.removeEventListener("keydown", onKeyDown, true);
                document.removeEventListener("pointerdown", onOutsidePointerDown, true);
                window.removeEventListener("resize", onViewportChange);
                window.removeEventListener("scroll", onViewportChange, true);
            },
        };
    }

    document.querySelectorAll("select.js-avatar-select").forEach((selectEl) => {
        if (selectEl.dataset.avatarSelectReady === "1") return;
        selectEl.dataset.avatarSelectReady = "1";

        const variant = selectEl.dataset.selectVariant || "";
        const wrapper = document.createElement("div");
        wrapper.className = "crm-avatar-select";
        if (variant === "inline") wrapper.classList.add("is-inline");
        if (variant === "sm") wrapper.classList.add("is-sm");

        const triggerBtn = document.createElement("button");
        triggerBtn.type = "button";
        triggerBtn.className = "crm-avatar-select-trigger";
        triggerBtn.setAttribute("aria-haspopup", "listbox");
        triggerBtn.setAttribute("aria-expanded", "false");
        if (selectEl.getAttribute("aria-label")) {
            triggerBtn.setAttribute("aria-label", selectEl.getAttribute("aria-label"));
        }

        const valueBox = document.createElement("span");
        valueBox.className = "crm-avatar-select-value";

        const chevron = document.createElement("i");
        chevron.className = "bi bi-chevron-down crm-avatar-select-chevron";

        triggerBtn.appendChild(valueBox);
        triggerBtn.appendChild(chevron);
        wrapper.appendChild(triggerBtn);

        selectEl.classList.add("d-none");
        selectEl.setAttribute("tabindex", "-1");
        selectEl.setAttribute("aria-hidden", "true");
        selectEl.parentNode.insertBefore(wrapper, selectEl.nextSibling);

        syncAvatarSelectUI(selectEl);

        triggerBtn.addEventListener("click", (e) => {
            e.preventDefault();
            e.stopPropagation();
            if (selectEl.disabled) return;
            openAvatarMenu(selectEl, triggerBtn);
        });

        selectEl.addEventListener("change", () => syncAvatarSelectUI(selectEl));

        const parentForm = selectEl.closest("form");
        if (parentForm) {
            parentForm.addEventListener("reset", () => {
                setTimeout(() => syncAvatarSelectUI(selectEl), 0);
            });
        }
    });

    // 10. Live-синхронизация Канбан-доски и табличного списка без перезагрузки
    function escapeLiveHtml(str) {
        const div = document.createElement("div");
        div.textContent = str ?? "";
        return div.innerHTML;
    }

    function formatIsoDateRu(isoStr) {
        if (!isoStr || typeof isoStr !== "string") return "";
        const parts = isoStr.split("-");
        if (parts.length !== 3) return isoStr;
        return `${parts[2]}.${parts[1]}.${parts[0]}`;
    }

    window.syncTaskCollabCounters = function (taskData) {
        if (!taskData || !taskData.id) return;
        const tid = String(taskData.id);
        const cmtCount = Number(taskData.comments_count ?? 0);
        const chkDone = Number(taskData.checklist_done ?? 0);
        const chkTotal = Number(taskData.checklist_total ?? 0);

        document.querySelectorAll(`.js-collab-cmt-count[data-task-id="${tid}"]`).forEach((el) => {
            el.textContent = String(cmtCount);
        });
        document.querySelectorAll(`.js-collab-chk-count[data-task-id="${tid}"]`).forEach((el) => {
            el.textContent = `${chkDone}/${chkTotal}`;
        });
    };

    function buildLiveKanbanCard(t) {
        const card = document.createElement("div");
        card.className = "kanban-card";
        card.setAttribute("draggable", "true");
        card.dataset.taskId = String(t.id);
        card.dataset.hours = String(t.estimated_hours || 0);

        const blockedBadge = t.is_blocked
            ? `<span class="badge bg-warning-subtle text-warning-emphasis border border-warning-subtle js-kanban-blocked" style="font-size: 0.68rem;" title="Ожидает завершения предыдущей задачи"><i class="bi bi-lock-fill"></i> Ждёт</span>`
            : "";
        const projHtml = t.project_code
            ? `<div class="text-muted mb-1 js-kanban-project" style="font-size: 0.74rem;">Проект: ${escapeLiveHtml(t.project_code)} · ${escapeLiveHtml(t.project_title || "")}</div>`
            : "";
        const firstName = (t.assignee_name || "").split(" ")[0] || "";
        const avatarBg = t.assignee_avatar_bg || "#dbeafe";
        const avatarFg = t.assignee_avatar_fg || "#1e40af";
        const dueCls = t.is_overdue ? "text-danger fw-bold" : "text-muted";
        const prog = Number(t.progress || 0);
        const cmtCount = Number(t.comments_count || 0);
        const chkDone = Number(t.checklist_done || 0);
        const chkTotal = Number(t.checklist_total || 0);

        card.innerHTML = `
            <div class="d-flex justify-content-between align-items-start gap-1 mb-1">
                <div class="d-flex flex-wrap gap-1 js-kanban-badges">
                    <span class="badge bg-${escapeLiveHtml(t.priority_badge || "secondary")} js-kanban-prio" style="font-size: 0.7rem;">${escapeLiveHtml(t.priority_label || "")}</span>
                    ${blockedBadge}
                </div>
                <button type="button"
                        class="btn btn-sm btn-outline-primary py-0 px-2 flex-shrink-0 js-open-task-btn"
                        style="font-size: 0.72rem;"
                        data-open-task="${t.id}"
                        title="Открыть задачу: редактирование, подзадачи и чат">
                    <i class="bi bi-pencil-square me-1"></i>Открыть
                </button>
            </div>
            <div class="fw-semibold small mb-1 js-kanban-title kanban-card-title">${escapeLiveHtml(t.title)}</div>
            ${projHtml}
            <div class="d-flex justify-content-between align-items-center mb-1" style="font-size: 0.72rem;">
                <span class="text-muted js-card-progress">${prog}%</span>
                <span class="${dueCls} js-kanban-due">
                    <i class="bi bi-calendar-event"></i> ${formatIsoDateRu(t.due_date)}
                </span>
            </div>
            <div class="progress mb-2" style="height: 4px;">
                <div class="progress-bar ${t.status === "done" ? "bg-success" : ""}" style="width: ${prog}%;"></div>
            </div>
            <div class="d-flex justify-content-between align-items-center pt-1 border-top">
                <div class="d-flex align-items-center gap-1">
                    <span class="avatar-circle js-kanban-avatar" style="width: 24px; height: 24px; font-size: 0.65rem; background-color: ${avatarBg}; color: ${avatarFg};">${escapeLiveHtml(t.assignee_initials || "")}</span>
                    <span class="small text-muted js-kanban-assignee" style="font-size: 0.75rem;">${escapeLiveHtml(firstName)}</span>
                </div>
                <div class="d-flex align-items-center gap-2 text-muted" style="font-size: 0.72rem;">
                    <span title="Подзадачи"><i class="bi bi-check2-square"></i> <span class="js-collab-chk-count" data-task-id="${t.id}">${chkDone}/${chkTotal}</span></span>
                    <span title="Сообщения в чате"><i class="bi bi-chat-dots"></i> <span class="js-collab-cmt-count" data-task-id="${t.id}">${cmtCount}</span></span>
                    <span class="js-kanban-hours"><i class="bi bi-clock"></i> ${Math.round(Number(t.estimated_hours || 0))}ч</span>
                </div>
            </div>
            <div class="mt-2 pt-1 border-top d-md-none">
                <select class="form-select form-select-sm py-0 px-2 js-kanban-status-select"
                        data-task-id="${t.id}"
                        aria-label="Статус задачи #${t.id}"
                        style="font-size: 0.72rem; min-height: 26px;">
                    <option value="new" ${t.status === "new" ? "selected" : ""}>Новая</option>
                    <option value="in_progress" ${t.status === "in_progress" ? "selected" : ""}>В работе</option>
                    <option value="review" ${t.status === "review" ? "selected" : ""}>На проверке</option>
                    <option value="done" ${t.status === "done" ? "selected" : ""}>Завершена</option>
                </select>
            </div>
        `;

        card.addEventListener("dragstart", () => {
            draggedCard = card;
            wasKanbanDragging = true;
            setTimeout(() => card.classList.add("opacity-50"), 0);
        });
        card.addEventListener("dragend", () => {
            card.classList.remove("opacity-50");
            draggedCard = null;
            setTimeout(() => { wasKanbanDragging = false; }, 60);
        });
        return card;
    }

    function updateExistingKanbanCard(card, t) {
        if (!card || !t) return;
        const targetZone = document.querySelector(`.kanban-dropzone[data-status="${t.status}"]`);
        const currentZone = card.closest(".kanban-dropzone");
        if (targetZone && currentZone !== targetZone) {
            targetZone.appendChild(card);
        }

        const titleEl = card.querySelector(".js-kanban-title, .fw-semibold.small.mb-1");
        if (titleEl && typeof t.title === "string") titleEl.textContent = t.title;

        let projEl = card.querySelector(".js-kanban-project");
        if (t.project_code) {
            const projText = `Проект: ${t.project_code} · ${t.project_title || ""}`;
            if (projEl) {
                projEl.textContent = projText;
            } else if (titleEl) {
                projEl = document.createElement("div");
                projEl.className = "text-muted mb-1 js-kanban-project";
                projEl.style.fontSize = "0.74rem";
                projEl.textContent = projText;
                titleEl.insertAdjacentElement("afterend", projEl);
            }
        } else if (projEl) {
            projEl.remove();
        }

        const prioEl = card.querySelector(".js-kanban-prio");
        if (prioEl && t.priority_badge && t.priority_label) {
            prioEl.className = `badge bg-${t.priority_badge} js-kanban-prio`;
            prioEl.textContent = t.priority_label;
        }

        const badgesWrap = card.querySelector(".js-kanban-badges");
        if (badgesWrap && typeof t.is_blocked === "boolean") {
            let blockedEl = badgesWrap.querySelector(".js-kanban-blocked");
            if (t.is_blocked && !blockedEl) {
                blockedEl = document.createElement("span");
                blockedEl.className = "badge bg-warning-subtle text-warning-emphasis border border-warning-subtle js-kanban-blocked";
                blockedEl.style.fontSize = "0.68rem";
                blockedEl.title = "Ожидает завершения предыдущей задачи";
                blockedEl.innerHTML = '<i class="bi bi-lock-fill"></i> Ждёт';
                badgesWrap.appendChild(blockedEl);
            } else if (!t.is_blocked && blockedEl) {
                blockedEl.remove();
            }
        }

        const dueEl = card.querySelector(".js-kanban-due");
        if (dueEl && t.due_date) {
            dueEl.className = `${t.is_overdue ? "text-danger fw-bold" : "text-muted"} js-kanban-due`;
            dueEl.innerHTML = `<i class="bi bi-calendar-event"></i> ${formatIsoDateRu(t.due_date)}`;
        }

        const prog = Number(t.progress ?? 0);
        const progLabel = card.querySelector(".js-card-progress");
        const progBar = card.querySelector(".progress-bar");
        if (progLabel) progLabel.textContent = prog + "%";
        if (progBar) {
            progBar.style.width = prog + "%";
            progBar.classList.toggle("bg-success", t.status === "done");
        }

        if (typeof t.estimated_hours === "number") {
            card.dataset.hours = String(t.estimated_hours);
            const hrsEl = card.querySelector(".js-kanban-hours");
            if (hrsEl) {
                hrsEl.innerHTML = `<i class="bi bi-clock"></i> ${Math.round(t.estimated_hours)}ч`;
            }
        }

        const avatarEl = card.querySelector(".avatar-circle");
        if (avatarEl && t.assignee_initials) {
            avatarEl.textContent = t.assignee_initials;
            if (t.assignee_avatar_bg) avatarEl.style.backgroundColor = t.assignee_avatar_bg;
            if (t.assignee_avatar_fg) avatarEl.style.color = t.assignee_avatar_fg;
        }
        const assigneeTextEl = card.querySelector(".js-kanban-assignee") || (avatarEl ? avatarEl.nextElementSibling : null);
        if (assigneeTextEl && t.assignee_name) {
            assigneeTextEl.textContent = t.assignee_name.split(" ")[0];
        }

        const mobileStatusSel = card.querySelector(".js-kanban-status-select");
        if (mobileStatusSel && t.status) {
            mobileStatusSel.value = t.status;
            mobileStatusSel.dataset.prevStatus = t.status;
        }

        window.syncTaskCollabCounters(t);
        syncHiddenTaskModal(t);
    }

    window.onLiveKanbanEvent = function(eventType, payload, entityId) {
        const board = document.querySelector(".kanban-board");
        if (!board) return;

        if (eventType === "task_deleted") {
            const delId = String(payload.deleted_id || entityId || "");
            const card = board.querySelector(`.kanban-card[data-task-id="${delId}"]`);
            if (card) card.remove();
            refreshKanbanCounters();
            return;
        }

        if (eventType === "task_created" && payload.task_inline) {
            const t = payload.task_inline;
            if (!board.querySelector(`.kanban-card[data-task-id="${t.id}"]`)) {
                const zone = board.querySelector(`.kanban-dropzone[data-status="${t.status}"]`);
                if (zone) {
                    zone.appendChild(buildLiveKanbanCard(t));
                }
            }
            refreshKanbanCounters();
            return;
        }

        const list = [payload.task_inline, ...(payload.related_inline || [])].filter(Boolean);
        list.forEach((t) => {
            const card = board.querySelector(`.kanban-card[data-task-id="${t.id}"]`);
            if (card) {
                updateExistingKanbanCard(card, t);
            } else {
                syncHiddenTaskModal(t);
            }
        });
        refreshKanbanCounters();
    };

    window.onLiveTaskTableEvent = function(eventType, payload, entityId) {
        const table = document.getElementById("tasksListTable") || document.querySelector(".inline-edit-table");
        if (!table) return;

        if (eventType === "task_deleted") {
            const delId = String(payload.deleted_id || entityId || "");
            const row = table.querySelector(`.js-inline-task-row[data-task-id="${delId}"]`);
            if (row) row.remove();
            return;
        }

        if (eventType === "task_created" && payload.task_inline) {
            const t = payload.task_inline;
            if (!table.querySelector(`.js-inline-task-row[data-task-id="${t.id}"]`)) {
                // Если открыт модальный диалог — не прерываем ввод, иначе мягко подгружаем новую строку
                if (!document.querySelector(".modal.show")) {
                    window.location.reload();
                }
            }
            return;
        }

        const list = [payload.task_inline, ...(payload.related_inline || [])].filter(Boolean);
        list.forEach((t) => {
            const row = table.querySelector(`.js-inline-task-row[data-task-id="${t.id}"]`);
            if (row) {
                applyTaskDataToInlineRow(row, t);
                flashInlineRowSaved(row);
            } else {
                syncHiddenTaskModal(t);
            }
        });
    };

});
