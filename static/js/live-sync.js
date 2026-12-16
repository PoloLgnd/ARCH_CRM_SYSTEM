(function () {
    const body = document.body;
    if (!body) return;
    const currentUserId = parseInt(body.dataset.currentUserId || "0", 10);
    if (!currentUserId) return;

    let cursor = parseInt(body.dataset.liveCursor || "0", 10) || 0;
    const pageLabel = body.dataset.pageLabel || document.title || "Рабочий стол";
    let eventSource = null;
    let pollTimer = null;
    let presenceTimer = null;
    const processedIds = new Set();

    let unreadCount = 0;
    let feedFilter = "all";
    let feedEvents = [];
    let isDrawerOpen = false;
    let activeCollabTaskId = null;

    const statusBadgeEl = document.getElementById("liveSyncStatusBadge");
    const statusTextEl = statusBadgeEl ? statusBadgeEl.querySelector(".live-sync-text") : null;
    const presenceBarEl = document.getElementById("livePresenceBar");
    const onlineCountLabelEl = document.getElementById("liveOnlineCountLabel");
    const unreadBadgeEl = document.getElementById("liveUnreadBadge");
    const feedListEl = document.getElementById("liveActivityFeedList");
    const drawerEl = document.getElementById("liveActivityDrawer");

    function escapeHtml(str) {
        const div = document.createElement("div");
        div.textContent = str ?? "";
        return div.innerHTML;
    }

    function setConnectionMode(mode) {
        if (!statusBadgeEl) return;
        statusBadgeEl.classList.remove("is-sse", "is-polling", "is-offline");
        if (mode === "sse") {
            statusBadgeEl.classList.add("is-sse");
            statusBadgeEl.title = "Подключено в реальном времени (SSE)";
            if (statusTextEl) statusTextEl.textContent = "Live";
        } else if (mode === "polling") {
            statusBadgeEl.classList.add("is-polling");
            statusBadgeEl.title = "Резервная синхронизация (HTTP Poll)";
            if (statusTextEl) statusTextEl.textContent = "Sync";
        } else {
            statusBadgeEl.classList.add("is-offline");
            statusBadgeEl.title = "Переподключение к серверу...";
            if (statusTextEl) statusTextEl.textContent = "Offline";
        }
    }

    // ==================== 1. LIVE ONLINE PRESENCE ====================
    function renderPresenceUsers(users) {
        if (onlineCountLabelEl) {
            onlineCountLabelEl.textContent = `Онлайн: ${Array.isArray(users) ? users.length : 1}`;
        }
        if (!presenceBarEl || !Array.isArray(users) || users.length === 0) return;

        const visible = users.slice(0, 6);
        const extra = users.length - visible.length;
        let html = visible.map((u) => {
            const bg = escapeHtml(u.avatar_bg || "#dbeafe");
            const fg = escapeHtml(u.avatar_fg || "#1e40af");
            const title = `${u.full_name}${u.is_self ? " (Вы)" : ""} · ${u.role_label} · ${u.active_page || "В сети"}`;
            return `
                <span class="live-presence-avatar" style="background-color: ${bg}; color: ${fg};" title="${escapeHtml(title)}">
                    ${escapeHtml(u.initials || "?")}
                    <span class="live-online-dot"></span>
                </span>
            `;
        }).join("");

        if (extra > 0) {
            html += `<span class="live-presence-avatar" style="background-color: #e2e8f0; color: #334155;" title="Ещё ${extra} онлайн">+${extra}</span>`;
        }
        presenceBarEl.innerHTML = html;
    }

    async function sendPresenceHeartbeat() {
        try {
            const resp = await fetch("/api/live/presence", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                credentials: "same-origin",
                body: JSON.stringify({ active_page: pageLabel }),
            });
            if (!resp.ok) return;
            const data = await resp.json();
            if (data.ok && Array.isArray(data.users)) {
                renderPresenceUsers(data.users);
            }
        } catch (_) {}
    }

    // ==================== 2. LIVE ACTIVITY FEED DRAWER ====================
    function updateUnreadBadge() {
        if (!unreadBadgeEl) return;
        if (unreadCount > 0 && !isDrawerOpen) {
            unreadBadgeEl.textContent = unreadCount > 99 ? "99+" : String(unreadCount);
            unreadBadgeEl.classList.remove("d-none");
        } else {
            unreadBadgeEl.classList.add("d-none");
        }
    }

    function getEventIconHtml(eventType) {
        const map = {
            task_created: '<i class="bi bi-plus-circle-fill text-success"></i>',
            task_updated: '<i class="bi bi-pencil-square text-primary"></i>',
            task_deleted: '<i class="bi bi-trash3-fill text-danger"></i>',
            task_comment_added: '<i class="bi bi-chat-dots-fill text-info"></i>',
            task_checklist_updated: '<i class="bi bi-check2-square text-primary"></i>',
            dep_created: '<i class="bi bi-diagram-3-fill text-primary"></i>',
            dep_deleted: '<i class="bi bi-scissors text-warning"></i>',
            project_created: '<i class="bi bi-folder-plus text-success"></i>',
            project_updated: '<i class="bi bi-folder-check text-primary"></i>',
            project_deleted: '<i class="bi bi-folder-x text-danger"></i>',
            event_created: '<i class="bi bi-calendar-plus text-primary"></i>',
            event_deleted: '<i class="bi bi-calendar-x text-secondary"></i>',
            client_created: '<i class="bi bi-building-add text-success"></i>',
            client_updated: '<i class="bi bi-building-check text-primary"></i>',
            client_deleted: '<i class="bi bi-building-dash text-danger"></i>',
            deal_created: '<i class="bi bi-briefcase-fill text-success"></i>',
            deal_updated: '<i class="bi bi-briefcase text-primary"></i>',
            deal_stage_changed: '<i class="bi bi-arrow-left-right text-warning"></i>',
            deal_converted: '<i class="bi bi-rocket-takeoff-fill text-success"></i>',
            deal_deleted: '<i class="bi bi-trash3 text-danger"></i>',
            contract_created: '<i class="bi bi-file-earmark-text-fill text-primary"></i>',
            invoice_created: '<i class="bi bi-receipt text-primary"></i>',
            invoice_paid: '<i class="bi bi-cash-coin text-success"></i>',
            payment_received: '<i class="bi bi-arrow-down-left-circle-fill text-success"></i>',
            expense_created: '<i class="bi bi-arrow-up-right-circle-fill text-danger"></i>',
            act_created: '<i class="bi bi-file-earmark-check-fill text-info"></i>',
            onec_sync_completed: '<i class="bi bi-arrow-repeat text-primary"></i>',
        };
        return map[eventType] || '<i class="bi bi-lightning-charge-fill text-primary"></i>';
    }

    function renderActivityFeed() {
        if (!feedListEl) return;
        const filtered = feedFilter === "others"
            ? feedEvents.filter((e) => Number(e.actor_id) !== currentUserId)
            : feedEvents;

        if (!filtered.length) {
            feedListEl.innerHTML = '<div class="text-center text-muted py-4 small">Событий по выбранному фильтру пока нет</div>';
            return;
        }

        feedListEl.innerHTML = filtered.map((ev) => {
            const bg = escapeHtml(ev.actor_avatar_bg || "#e2e8f0");
            const fg = escapeHtml(ev.actor_avatar_fg || "#334155");
            const initials = escapeHtml(ev.actor_initials || "?");
            const isTaskClickable = ev.entity_type === "task" && ev.entity_id && ev.event_type !== "task_deleted";
            const freshCls = ev.__fresh ? "is-fresh" : "";
            const clickAttr = isTaskClickable ? `data-feed-task-id="${ev.entity_id}" style="cursor: pointer;"` : "";
            return `
                <div class="live-feed-item ${freshCls}" ${clickAttr}>
                    <div class="d-flex align-items-start gap-2">
                        <span class="avatar-circle flex-shrink-0 mt-1" style="width: 28px; height: 28px; font-size: 0.68rem; background-color: ${bg}; color: ${fg};">
                            ${initials}
                        </span>
                        <div class="flex-grow-1 min-w-0">
                            <div class="small text-dark lh-sm">${getEventIconHtml(ev.event_type)} ${escapeHtml(ev.summary)}</div>
                            <div class="d-flex justify-content-between align-items-center mt-1" style="font-size: 0.7rem; color: #64748b;">
                                <span>${escapeHtml(ev.time_fmt || "")}</span>
                                ${isTaskClickable ? '<span class="text-primary">Открыть задачу →</span>' : ""}
                            </div>
                        </div>
                    </div>
                </div>
            `;
        }).join("");
    }

    async function loadActivityHistory() {
        if (!feedListEl) return;
        try {
            const resp = await fetch("/api/live/history?limit=40", { credentials: "same-origin" });
            if (!resp.ok) return;
            const data = await resp.json();
            if (data.ok && Array.isArray(data.events)) {
                feedEvents = data.events;
                renderActivityFeed();
            }
        } catch (_) {}
    }

    if (drawerEl) {
        drawerEl.addEventListener("show.bs.offcanvas", () => {
            isDrawerOpen = true;
            unreadCount = 0;
            updateUnreadBadge();
            loadActivityHistory();
        });
        drawerEl.addEventListener("hidden.bs.offcanvas", () => {
            isDrawerOpen = false;
        });
    }

    document.querySelectorAll(".js-feed-filter").forEach((btn) => {
        btn.addEventListener("click", () => {
            document.querySelectorAll(".js-feed-filter").forEach((b) => {
                b.classList.remove("btn-primary", "active");
                b.classList.add("btn-outline-primary");
            });
            btn.classList.remove("btn-outline-primary");
            btn.classList.add("btn-primary", "active");
            feedFilter = btn.dataset.filter || "all";
            renderActivityFeed();
        });
    });

    if (feedListEl) {
        feedListEl.addEventListener("click", (e) => {
            const item = e.target.closest("[data-feed-task-id]");
            if (!item) return;
            const tid = parseInt(item.dataset.feedTaskId || "0", 10);
            if (!tid) return;
            if (drawerEl) {
                const inst = bootstrap.Offcanvas.getInstance(drawerEl);
                if (inst) inst.hide();
            }
            window.openTaskModal(tid);
        });
    }

    // ==================== 3. ЕДИНОЕ ОКНО ЗАДАЧИ (РЕДАКТИРОВАНИЕ + ЧЕК-ЛИСТ + ЧАТ + СВЯЗИ) ====================
    const collabModalEl = document.getElementById("taskCollabModal");
    const collabTaskIdBadge = document.getElementById("collabTaskIdBadge");
    const collabTaskStatusBadge = document.getElementById("collabTaskStatusBadge");
    const collabTaskPriorityBadge = document.getElementById("collabTaskPriorityBadge");
    const collabTaskProjectLink = document.getElementById("collabTaskProjectLink");
    const collabTaskProjectLabel = document.getElementById("collabTaskProjectLabel");
    const collabTaskProjectFallback = document.getElementById("collabTaskProjectFallback");
    const collabTaskDeadlineBadge = document.getElementById("collabTaskDeadlineBadge");
    const collabTaskBlockedBadge = document.getElementById("collabTaskBlockedBadge");
    const collabTaskTitle = document.getElementById("collabTaskTitle");
    const taskModalSaveState = document.getElementById("taskModalSaveState");

    const taskModalTitleInput = document.getElementById("taskModalTitleInput");
    const taskModalDescInput = document.getElementById("taskModalDescInput");
    const taskModalProjectSelect = document.getElementById("taskModalProjectSelect");
    const taskModalOpenProjectBtn = document.getElementById("taskModalOpenProjectBtn");
    const taskModalAssigneeSelect = document.getElementById("taskModalAssigneeSelect");
    const taskModalAssigneeAvatar = document.getElementById("taskModalAssigneeAvatar");
    const taskModalStatusSelect = document.getElementById("taskModalStatusSelect");
    const taskModalPrioritySelect = document.getElementById("taskModalPrioritySelect");
    const taskModalHoursInput = document.getElementById("taskModalHoursInput");
    const taskModalStartDateInput = document.getElementById("taskModalStartDateInput");
    const taskModalDueDateInput = document.getElementById("taskModalDueDateInput");
    const taskModalDueHint = document.getElementById("taskModalDueHint");
    const taskModalProgressRange = document.getElementById("taskModalProgressRange");
    const taskModalProgressBadge = document.getElementById("taskModalProgressBadge");
    const taskModalSaveBtn = document.getElementById("taskModalSaveBtn");
    const taskModalCreatedAt = document.getElementById("taskModalCreatedAt");
    const taskModalCreatorName = document.getElementById("taskModalCreatorName");
    const taskModalDeleteBtn = document.getElementById("taskModalDeleteBtn");

    const collabChecklistBadge = document.getElementById("collabChecklistProgressBadge");
    const collabChecklistBar = document.getElementById("collabChecklistProgressBar");
    const collabChecklistContainer = document.getElementById("collabChecklistContainer");
    const collabAddChecklistForm = document.getElementById("collabAddChecklistForm");
    const collabChecklistInput = document.getElementById("collabChecklistInput");
    const collabCommentsCount = document.getElementById("collabCommentsCount");
    const collabCommentsContainer = document.getElementById("collabCommentsContainer");
    const collabAddCommentForm = document.getElementById("collabAddCommentForm");
    const collabCommentInput = document.getElementById("collabCommentInput");

    const taskModalLinksList = document.getElementById("taskModalLinksList");
    const taskModalAddDepForm = document.getElementById("taskModalAddDepForm");
    const taskModalPredSelect = document.getElementById("taskModalPredSelect");

    let currentModalTask = null;
    let modalUsersMap = {};

    function setModalSaveBadge(mode, text) {
        if (!taskModalSaveState) return;
        taskModalSaveState.classList.remove(
            "d-none",
            "bg-success-subtle", "text-success", "border-success-subtle",
            "bg-warning-subtle", "text-warning-emphasis", "border-warning-subtle",
            "bg-primary-subtle", "text-primary", "border-primary-subtle",
            "bg-danger-subtle", "text-danger", "border-danger-subtle"
        );
        if (mode === "hidden") {
            taskModalSaveState.classList.add("d-none");
            return;
        }
        if (mode === "saving") {
            taskModalSaveState.classList.add("bg-primary-subtle", "text-primary", "border-primary-subtle");
            taskModalSaveState.textContent = text || "Сохранение...";
        } else if (mode === "dirty") {
            taskModalSaveState.classList.add("bg-warning-subtle", "text-warning-emphasis", "border-warning-subtle");
            taskModalSaveState.textContent = text || "Есть изменения";
        } else if (mode === "error") {
            taskModalSaveState.classList.add("bg-danger-subtle", "text-danger", "border-danger-subtle");
            taskModalSaveState.textContent = text || "Ошибка";
        } else {
            taskModalSaveState.classList.add("bg-success-subtle", "text-success", "border-success-subtle");
            taskModalSaveState.textContent = text || "Сохранено ✓";
        }
    }

    function updateModalProgressUI(rawVal) {
        const val = Math.max(0, Math.min(100, parseInt(rawVal, 10) || 0));
        if (taskModalProgressRange) {
            if (typeof window.syncProgressRangeVisual === "function") {
                window.syncProgressRangeVisual(taskModalProgressRange, val, null);
            } else {
                const color = val >= 100 ? "#16a34a" : (val <= 0 ? "#64748b" : (val < 35 ? "#f59e0b" : "#2563eb"));
                taskModalProgressRange.value = String(val);
                taskModalProgressRange.style.setProperty("--progress-pct", val + "%");
                taskModalProgressRange.style.setProperty("--progress-fill-color", color);
            }
        }
        if (taskModalProgressBadge) {
            taskModalProgressBadge.textContent = `${val}%`;
            taskModalProgressBadge.className = "badge " + (
                val >= 100 ? "bg-success" : (val <= 0 ? "bg-secondary" : (val < 35 ? "bg-warning text-dark" : "bg-primary"))
            );
        }
    }

    function syncModalAssigneeAvatar(userId) {
        if (!taskModalAssigneeAvatar) return;
        const u = modalUsersMap[String(userId)];
        if (u) {
            taskModalAssigneeAvatar.textContent = u.initials || "?";
            taskModalAssigneeAvatar.style.backgroundColor = u.avatar_bg || "#dbeafe";
            taskModalAssigneeAvatar.style.color = u.avatar_fg || "#1e40af";
            taskModalAssigneeAvatar.title = `${u.full_name}${u.position ? " · " + u.position : ""}`;
        } else if (currentModalTask) {
            taskModalAssigneeAvatar.textContent = currentModalTask.assignee_initials || "?";
            taskModalAssigneeAvatar.style.backgroundColor = currentModalTask.assignee_avatar_bg || "#dbeafe";
            taskModalAssigneeAvatar.style.color = currentModalTask.assignee_avatar_fg || "#1e40af";
        }
    }

    function syncModalProjectLinkBtn(projectId) {
        if (!taskModalOpenProjectBtn) return;
        if (projectId) {
            taskModalOpenProjectBtn.href = `/projects/${encodeURIComponent(projectId)}`;
            taskModalOpenProjectBtn.classList.remove("disabled");
        } else {
            taskModalOpenProjectBtn.href = "#";
            taskModalOpenProjectBtn.classList.add("disabled");
        }
    }

    function formatIsoRu(isoStr) {
        if (!isoStr || typeof isoStr !== "string") return "—";
        const parts = isoStr.slice(0, 10).split("-");
        if (parts.length !== 3) return isoStr;
        return `${parts[2]}.${parts[1]}.${parts[0]}`;
    }

    function computeDeadlineInfo(taskData) {
        const dueFmt = taskData.due_date_fmt || formatIsoRu(taskData.due_date);
        const startFmt = taskData.start_date_fmt || formatIsoRu(taskData.start_date);
        let daysLeft = taskData.days_left;
        if (typeof daysLeft !== "number" && taskData.due_date) {
            const now = new Date();
            const todayZero = new Date(now.getFullYear(), now.getMonth(), now.getDate());
            const dueDt = new Date(taskData.due_date.slice(0, 10) + "T00:00:00");
            daysLeft = Math.round((dueDt - todayZero) / 86400000);
        }

        if (taskData.status === "done") {
            return {
                badgeCls: "bg-success-subtle text-success border border-success-subtle",
                badgeText: `${startFmt} → Срок: ${dueFmt} (Выполнена)`,
                hintText: "Выполнена",
                hintCls: "text-success fw-semibold",
            };
        }
        if (taskData.is_overdue || (typeof daysLeft === "number" && daysLeft < 0)) {
            const overdueDays = typeof daysLeft === "number" ? Math.abs(daysLeft) : 1;
            return {
                badgeCls: "bg-danger-subtle text-danger border border-danger-subtle fw-semibold",
                badgeText: `${startFmt} → Срок: ${dueFmt} (Просрочено ${overdueDays} дн.)`,
                hintText: `Просрочено на ${overdueDays} дн.`,
                hintCls: "text-danger fw-bold",
            };
        }
        if (daysLeft === 0) {
            return {
                badgeCls: "bg-warning-subtle text-warning-emphasis border border-warning-subtle fw-semibold",
                badgeText: `${startFmt} → Срок сдачи: сегодня (${dueFmt})`,
                hintText: "Сдать сегодня",
                hintCls: "text-warning-emphasis fw-semibold",
            };
        }
        if (typeof daysLeft === "number" && daysLeft <= 2) {
            return {
                badgeCls: "bg-warning-subtle text-warning-emphasis border border-warning-subtle",
                badgeText: `${startFmt} → Срок: ${dueFmt} (Осталось ${daysLeft} дн.)`,
                hintText: `Осталось ${daysLeft} дн.`,
                hintCls: "text-warning-emphasis fw-semibold",
            };
        }
        const suffix = typeof daysLeft === "number" ? ` (Осталось ${daysLeft} дн.)` : "";
        return {
            badgeCls: "bg-light text-dark border",
            badgeText: `${startFmt} → Срок: ${dueFmt}${suffix}`,
            hintText: typeof daysLeft === "number" ? `Осталось ${daysLeft} дн.` : "",
            hintCls: "text-muted",
        };
    }

    function renderCollabChecklist(items) {
        if (!collabChecklistContainer) return;
        const list = Array.isArray(items) ? items : [];
        const doneCount = list.filter((i) => i.is_done).length;
        const pct = list.length > 0 ? Math.round((doneCount / list.length) * 100) : 0;

        if (collabChecklistBadge) {
            collabChecklistBadge.textContent = `${doneCount} / ${list.length}`;
        }
        if (collabChecklistBar) {
            collabChecklistBar.style.width = `${pct}%`;
            collabChecklistBar.className = `progress-bar ${pct === 100 && list.length > 0 ? "bg-success" : "bg-primary"}`;
        }

        if (!list.length) {
            collabChecklistContainer.innerHTML = '<div class="text-muted small py-3 text-center">Подзадач пока нет. Добавьте первый пункт выше.</div>';
            return;
        }

        collabChecklistContainer.innerHTML = list.map((item) => `
            <div class="collab-checklist-item ${item.is_done ? "is-done" : ""}" data-chk-id="${item.id}">
                <input class="form-check-input mt-0 js-collab-chk-toggle" type="checkbox" data-chk-id="${item.id}" ${item.is_done ? "checked" : ""}>
                <span class="small flex-grow-1 collab-checklist-text">${escapeHtml(item.title)}</span>
                <button type="button" class="btn btn-link btn-sm text-danger p-0 js-collab-chk-del" data-chk-id="${item.id}" title="Удалить подзадачу">
                    <i class="bi bi-x-lg" style="font-size: 0.72rem;"></i>
                </button>
            </div>
        `).join("");
    }

    function renderCollabComments(comments) {
        if (!collabCommentsContainer) return;
        const list = Array.isArray(comments) ? comments : [];
        if (collabCommentsCount) {
            collabCommentsCount.textContent = String(list.length);
        }

        if (!list.length) {
            collabCommentsContainer.innerHTML = '<div class="text-muted small py-4 text-center">Сообщений пока нет. Напишите первым!</div>';
            return;
        }

        collabCommentsContainer.innerHTML = list.map((c) => {
            const isOwn = Number(c.author_id) === currentUserId;
            const bg = escapeHtml(c.author_avatar_bg || "#dbeafe");
            const fg = escapeHtml(c.author_avatar_fg || "#1e40af");
            return `
                <div class="collab-comment-bubble ${isOwn ? "is-own" : ""}" data-comment-id="${c.id}">
                    <div class="d-flex justify-content-between align-items-center mb-1 gap-2">
                        <div class="d-flex align-items-center gap-1 min-w-0">
                            <span class="avatar-circle flex-shrink-0" style="width: 20px; height: 20px; font-size: 0.6rem; background-color: ${bg}; color: ${fg};">
                                ${escapeHtml(c.author_initials || "?")}
                            </span>
                            <span class="fw-semibold text-truncate" style="font-size: 0.75rem;">${escapeHtml(c.author_name)}</span>
                        </div>
                        <span class="text-muted flex-shrink-0" style="font-size: 0.68rem;">${escapeHtml(c.created_at || "")}</span>
                    </div>
                    <div class="small text-dark" style="white-space: pre-wrap;">${escapeHtml(c.body)}</div>
                </div>
            `;
        }).join("");
        collabCommentsContainer.scrollTop = collabCommentsContainer.scrollHeight;
    }

    function renderModalLinks(taskData, availablePreds) {
        if (taskModalLinksList) {
            const incoming = Array.isArray(taskData.incoming_links) ? taskData.incoming_links : [];
            const outgoing = Array.isArray(taskData.outgoing_links) ? taskData.outgoing_links : [];
            if (!incoming.length && !outgoing.length) {
                taskModalLinksList.innerHTML = '<div class="text-muted" style="font-size: 0.76rem;">Эта задача не связана с другими задачами.</div>';
            } else {
                const incHtml = incoming.map((l) => `
                    <div class="d-flex justify-content-between align-items-center bg-light border rounded px-2 py-1 small">
                        <span class="text-truncate me-2">
                            <span class="text-muted">Вытекает из:</span>
                            <span class="badge bg-white text-dark border">${escapeHtml(l.predecessor_project_code)}</span>
                            <a href="#" class="text-decoration-none fw-semibold" data-open-task="${l.predecessor_id}">#${l.predecessor_id} ${escapeHtml(l.predecessor_title)}</a>
                        </span>
                        <button type="button" class="btn btn-link btn-sm text-danger p-0 js-modal-del-dep" data-dep-id="${l.id}" title="Удалить связь">
                            <i class="bi bi-x-circle"></i>
                        </button>
                    </div>
                `).join("");
                const outHtml = outgoing.map((l) => `
                    <div class="d-flex justify-content-between align-items-center bg-light border rounded px-2 py-1 small">
                        <span class="text-truncate me-2">
                            <span class="text-muted">Открывает:</span>
                            <span class="badge bg-white text-dark border">${escapeHtml(l.successor_project_code)}</span>
                            <a href="#" class="text-decoration-none fw-semibold" data-open-task="${l.successor_id}">#${l.successor_id} ${escapeHtml(l.successor_title)}</a>
                        </span>
                        <button type="button" class="btn btn-link btn-sm text-danger p-0 js-modal-del-dep" data-dep-id="${l.id}" title="Удалить связь">
                            <i class="bi bi-x-circle"></i>
                        </button>
                    </div>
                `).join("");
                taskModalLinksList.innerHTML = incHtml + outHtml;
            }
        }

        if (taskModalPredSelect && Array.isArray(availablePreds)) {
            const existingPredIds = new Set((taskData.incoming_links || []).map((l) => String(l.predecessor_id)));
            const opts = ['<option value="">+ Выбрать задачу-источник (предшественника)...</option>'];
            availablePreds.forEach((t) => {
                if (!existingPredIds.has(String(t.id))) {
                    opts.push(`<option value="${t.id}">[${escapeHtml(t.project_code)}] #${t.id} ${escapeHtml(t.title)}</option>`);
                }
            });
            taskModalPredSelect.innerHTML = opts.join("");
        }
    }

    function applyCollabTaskHeader(taskData) {
        if (!taskData) return;
        currentModalTask = taskData;

        if (collabTaskIdBadge) collabTaskIdBadge.textContent = `#${taskData.id}`;
        if (collabTaskTitle) collabTaskTitle.textContent = taskData.title || `Задача #${taskData.id}`;
        if (collabTaskStatusBadge) {
            collabTaskStatusBadge.className = `badge bg-${taskData.status_badge || "secondary"}`;
            collabTaskStatusBadge.textContent = `${taskData.status_label || ""} (${taskData.progress ?? 0}%)`;
        }
        if (collabTaskPriorityBadge) {
            collabTaskPriorityBadge.className = `badge bg-${taskData.priority_badge || "light text-dark border"}`;
            collabTaskPriorityBadge.textContent = taskData.priority_label || "";
        }

        if (collabTaskProjectLink && collabTaskProjectFallback) {
            if (taskData.project_id) {
                collabTaskProjectLink.href = `/projects/${encodeURIComponent(taskData.project_id)}`;
                collabTaskProjectLabel.textContent = taskData.project_code
                    ? `${taskData.project_code} · ${taskData.project_title}`
                    : taskData.project_title;
                collabTaskProjectLink.classList.remove("d-none");
                collabTaskProjectFallback.classList.add("d-none");
            } else {
                collabTaskProjectLink.classList.add("d-none");
                collabTaskProjectFallback.classList.remove("d-none");
            }
        }

        const dl = computeDeadlineInfo(taskData);
        if (collabTaskDeadlineBadge) {
            collabTaskDeadlineBadge.className = `badge ${dl.badgeCls}`;
            collabTaskDeadlineBadge.innerHTML = `<i class="bi bi-calendar-event me-1"></i>${escapeHtml(dl.badgeText)}`;
        }
        if (taskModalDueHint) {
            taskModalDueHint.className = `small ${dl.hintCls}`;
            taskModalDueHint.textContent = dl.hintText;
        }
        if (collabTaskBlockedBadge) {
            collabTaskBlockedBadge.classList.toggle("d-none", !taskData.is_blocked);
        }
    }

    function populateModalFormFields(taskData, forceAll = false) {
        if (!taskData) return;
        const activeEl = document.activeElement;

        if (taskModalTitleInput && (forceAll || activeEl !== taskModalTitleInput)) {
            taskModalTitleInput.value = taskData.title || "";
        }
        if (taskModalDescInput && (forceAll || activeEl !== taskModalDescInput)) {
            taskModalDescInput.value = taskData.description || "";
        }
        if (taskModalProjectSelect && (forceAll || activeEl !== taskModalProjectSelect)) {
            taskModalProjectSelect.value = String(taskData.project_id || "");
            syncModalProjectLinkBtn(taskData.project_id);
        }
        if (taskModalAssigneeSelect && (forceAll || activeEl !== taskModalAssigneeSelect)) {
            taskModalAssigneeSelect.value = String(taskData.assignee_id || "");
            syncModalAssigneeAvatar(taskData.assignee_id);
        }
        if (taskModalStatusSelect && (forceAll || activeEl !== taskModalStatusSelect)) {
            taskModalStatusSelect.value = taskData.status || "new";
        }
        if (taskModalPrioritySelect && (forceAll || activeEl !== taskModalPrioritySelect)) {
            taskModalPrioritySelect.value = taskData.priority || "medium";
        }
        if (taskModalHoursInput && (forceAll || activeEl !== taskModalHoursInput)) {
            taskModalHoursInput.value = String(Math.round(Number(taskData.estimated_hours || 8)));
        }
        if (taskModalStartDateInput && taskData.start_date && (forceAll || activeEl !== taskModalStartDateInput)) {
            taskModalStartDateInput.value = taskData.start_date;
        }
        if (taskModalDueDateInput && taskData.due_date && (forceAll || activeEl !== taskModalDueDateInput)) {
            if (taskData.start_date) taskModalDueDateInput.min = taskData.start_date;
            taskModalDueDateInput.value = taskData.due_date;
            taskModalDueDateInput.classList.toggle("is-invalid", Boolean(taskData.is_overdue));
        }
        if (forceAll || activeEl !== taskModalProgressRange) {
            updateModalProgressUI(taskData.progress ?? 0);
        }
        if (taskModalCreatedAt) {
            taskModalCreatedAt.textContent = taskData.created_at_fmt || formatIsoRu(taskData.start_date);
        }
        if (taskModalCreatorName) {
            taskModalCreatorName.textContent = taskData.creator_name || "—";
        }
    }

    function populateModalSelectOptions(projects, users) {
        if (taskModalProjectSelect && Array.isArray(projects)) {
            const opts = ['<option value="">Без проекта</option>'];
            projects.forEach((p) => {
                opts.push(`<option value="${p.id}">${escapeHtml(p.code)} · ${escapeHtml(p.title)}</option>`);
            });
            taskModalProjectSelect.innerHTML = opts.join("");
        }
        if (taskModalAssigneeSelect && Array.isArray(users)) {
            modalUsersMap = {};
            const opts = [];
            users.forEach((u) => {
                modalUsersMap[String(u.id)] = u;
                const pos = u.position ? ` (${u.position})` : "";
                const inactive = u.is_active_user ? "" : " [неактивен]";
                opts.push(`<option value="${u.id}">${escapeHtml(u.full_name)}${escapeHtml(pos)}${inactive}</option>`);
            });
            taskModalAssigneeSelect.innerHTML = opts.join("");
        }
    }

    function broadcastTaskUpdateLocally(data) {
        if (!data || !data.task) return;
        const t = data.task;
        if (typeof window.syncTaskCollabCounters === "function") {
            window.syncTaskCollabCounters(t);
        }
        const evPayload = {
            task_inline: t,
            related_inline: data.related_tasks || [],
            task_gantt: data.task_gantt || null,
            updated_tasks: data.updated_tasks || null,
            dependency_links: data.dependency_links || null,
        };
        if (typeof window.onLiveTaskTableEvent === "function") {
            window.onLiveTaskTableEvent("task_updated", evPayload, t.id);
        }
        if (typeof window.onLiveKanbanEvent === "function") {
            window.onLiveKanbanEvent("task_updated", evPayload, t.id);
        }
        if (typeof window.onLiveGanttEvent === "function") {
            window.onLiveGanttEvent("task_updated", evPayload, t.id);
        }
        if (window.crmCalendarInstance && typeof window.crmCalendarInstance.refetchEvents === "function") {
            window.crmCalendarInstance.refetchEvents();
        }
        if (typeof window.onLiveDashboardEvent === "function") {
            window.onLiveDashboardEvent("task_updated", evPayload);
        }
    }

    async function patchModalTask(fields, showSavedToast = false) {
        if (!activeCollabTaskId || !fields || Object.keys(fields).length === 0) return null;
        setModalSaveBadge("saving", "Сохранение...");
        try {
            const resp = await fetch(`/api/tasks/${activeCollabTaskId}`, {
                method: "PATCH",
                headers: { "Content-Type": "application/json" },
                credentials: "same-origin",
                body: JSON.stringify(fields),
            });
            const data = await resp.json();
            if (!resp.ok || !data.ok) {
                setModalSaveBadge("error", "Ошибка сохранения");
                if (typeof window.showCrmToast === "function") {
                    window.showCrmToast(data.error || "Не удалось сохранить изменения.", "danger");
                }
                if (currentModalTask) {
                    populateModalFormFields(currentModalTask, true);
                }
                return null;
            }
            applyCollabTaskHeader(data.task);
            populateModalFormFields(data.task, true);
            renderModalLinks(data.task, null);
            setModalSaveBadge("saved", "Сохранено ✓");
            broadcastTaskUpdateLocally(data);
            if (showSavedToast && typeof window.showCrmToast === "function") {
                window.showCrmToast(`Задача #${data.task.id} сохранена`, "success");
            }
            return data;
        } catch (err) {
            setModalSaveBadge("error", "Ошибка сети");
            console.error("Ошибка сохранения задачи:", err);
            return null;
        }
    }

    async function refreshOpenTaskDetails(silent = false) {
        if (!activeCollabTaskId) return;
        try {
            const resp = await fetch(`/api/tasks/${activeCollabTaskId}/details`, { credentials: "same-origin" });
            if (!resp.ok) return;
            const data = await resp.json();
            if (!data.ok) return;
            populateModalSelectOptions(data.projects, data.users);
            applyCollabTaskHeader(data.task);
            populateModalFormFields(data.task, !silent);
            renderModalLinks(data.task, data.available_predecessors);
            renderCollabChecklist(data.checklist);
            renderCollabComments(data.comments);
            if (taskModalDeleteBtn) {
                taskModalDeleteBtn.classList.toggle("d-none", !data.can_delete);
            }
            if (!silent) {
                setModalSaveBadge("saved", "Актуально");
            }
        } catch (err) {
            console.error("Ошибка загрузки карточки задачи:", err);
        }
    }

    window.syncActiveTaskModal = function (taskData) {
        if (!activeCollabTaskId || !taskData || Number(taskData.id) !== Number(activeCollabTaskId)) return;
        applyCollabTaskHeader(taskData);
        populateModalFormFields(taskData, false);
    };

    window.openTaskModal = async function (taskId) {
        const tid = parseInt(taskId, 10);
        if (!tid || !collabModalEl) return;
        activeCollabTaskId = tid;
        currentModalTask = null;

        if (collabTaskIdBadge) collabTaskIdBadge.textContent = `#${tid}`;
        if (collabTaskTitle) collabTaskTitle.textContent = "Загрузка данных задачи...";
        if (taskModalTitleInput) taskModalTitleInput.value = "";
        if (taskModalDescInput) taskModalDescInput.value = "";
        if (taskModalDeleteBtn) taskModalDeleteBtn.classList.add("d-none");
        if (taskModalLinksList) taskModalLinksList.innerHTML = "";
        setModalSaveBadge("hidden", "");
        if (collabChecklistContainer) {
            collabChecklistContainer.innerHTML = '<div class="text-muted small py-3 text-center">Загрузка подзадач...</div>';
        }
        if (collabCommentsContainer) {
            collabCommentsContainer.innerHTML = '<div class="text-muted small py-3 text-center">Загрузка чата...</div>';
        }

        bootstrap.Modal.getOrCreateInstance(collabModalEl).show();
        await refreshOpenTaskDetails(false);
    };
    window.openTaskCollabModal = window.openTaskModal;

    function collectDirtyTextFields() {
        if (!currentModalTask) return {};
        const patch = {};
        if (taskModalTitleInput) {
            const val = taskModalTitleInput.value.trim();
            if (val && val !== (currentModalTask.title || "")) {
                patch.title = val;
            }
        }
        if (taskModalDescInput) {
            const val = taskModalDescInput.value.trim();
            if (val !== (currentModalTask.description || "").trim()) {
                patch.description = val;
            }
        }
        if (taskModalHoursInput) {
            const hrs = parseFloat(taskModalHoursInput.value);
            if (!Number.isNaN(hrs) && hrs > 0 && hrs !== Number(currentModalTask.estimated_hours || 8)) {
                patch.estimated_hours = hrs;
            }
        }
        return patch;
    }

    if (collabModalEl) {
        collabModalEl.addEventListener("hide.bs.modal", () => {
            const dirty = collectDirtyTextFields();
            if (Object.keys(dirty).length > 0) {
                patchModalTask(dirty, false);
            }
        });
        collabModalEl.addEventListener("hidden.bs.modal", () => {
            activeCollabTaskId = null;
            currentModalTask = null;
        });
    }

    // Привязки редактирования полей в едином окне задачи
    if (taskModalTitleInput) {
        taskModalTitleInput.addEventListener("input", () => setModalSaveBadge("dirty", "Есть изменения"));
        taskModalTitleInput.addEventListener("keydown", (e) => {
            if (e.key === "Enter") {
                e.preventDefault();
                taskModalTitleInput.blur();
            }
        });
        taskModalTitleInput.addEventListener("change", () => {
            const nextTitle = taskModalTitleInput.value.trim();
            if (!nextTitle) {
                if (typeof window.showCrmToast === "function") {
                    window.showCrmToast("Название задачи не может быть пустым.", "warning");
                }
                if (currentModalTask) taskModalTitleInput.value = currentModalTask.title;
                return;
            }
            if (!currentModalTask || nextTitle !== currentModalTask.title) {
                patchModalTask({ title: nextTitle }, false);
            }
        });
    }

    if (taskModalDescInput) {
        taskModalDescInput.addEventListener("input", () => setModalSaveBadge("dirty", "Есть изменения"));
        taskModalDescInput.addEventListener("change", () => {
            const nextDesc = taskModalDescInput.value.trim();
            if (!currentModalTask || nextDesc !== (currentModalTask.description || "").trim()) {
                patchModalTask({ description: nextDesc }, false);
            }
        });
    }

    if (taskModalHoursInput) {
        taskModalHoursInput.addEventListener("input", () => setModalSaveBadge("dirty", "Есть изменения"));
        taskModalHoursInput.addEventListener("change", () => {
            const hrs = parseFloat(taskModalHoursInput.value);
            if (Number.isNaN(hrs) || hrs <= 0) {
                if (currentModalTask) taskModalHoursInput.value = String(Math.round(currentModalTask.estimated_hours || 8));
                return;
            }
            if (!currentModalTask || hrs !== Number(currentModalTask.estimated_hours || 8)) {
                patchModalTask({ estimated_hours: hrs }, false);
            }
        });
    }

    if (taskModalProjectSelect) {
        taskModalProjectSelect.addEventListener("change", () => {
            const pid = taskModalProjectSelect.value;
            syncModalProjectLinkBtn(pid);
            patchModalTask({ project_id: pid }, false);
        });
    }

    if (taskModalAssigneeSelect) {
        taskModalAssigneeSelect.addEventListener("change", () => {
            const aid = taskModalAssigneeSelect.value;
            syncModalAssigneeAvatar(aid);
            patchModalTask({ assignee_id: aid }, false);
        });
    }

    if (taskModalPrioritySelect) {
        taskModalPrioritySelect.addEventListener("change", () => {
            patchModalTask({ priority: taskModalPrioritySelect.value }, false);
        });
    }

    if (taskModalStatusSelect) {
        taskModalStatusSelect.addEventListener("change", () => {
            const st = taskModalStatusSelect.value;
            let prog = parseInt(taskModalProgressRange ? taskModalProgressRange.value : "0", 10) || 0;
            if (st === "done") prog = 100;
            else if (st === "new") prog = 0;
            else if (st === "in_progress") {
                if (prog === 0) prog = 15;
                else if (prog === 100) prog = 75;
            } else if (st === "review") {
                if (prog === 0 || prog === 100) prog = 90;
            }
            updateModalProgressUI(prog);
            patchModalTask({ status: st, progress: prog }, false);
        });
    }

    function commitModalProgress(rawVal) {
        const val = Math.max(0, Math.min(100, parseInt(rawVal, 10) || 0));
        updateModalProgressUI(val);
        let st = taskModalStatusSelect ? taskModalStatusSelect.value : "in_progress";
        if (val === 100 && st !== "review") st = "done";
        else if (val === 0 && st === "done") st = "new";
        else if (val > 0 && val < 100 && (st === "new" || st === "done")) st = "in_progress";
        if (taskModalStatusSelect) taskModalStatusSelect.value = st;
        patchModalTask({ progress: val, status: st }, false);
    }

    if (taskModalProgressRange) {
        taskModalProgressRange.addEventListener("input", () => {
            updateModalProgressUI(taskModalProgressRange.value);
        });
        taskModalProgressRange.addEventListener("change", () => {
            commitModalProgress(taskModalProgressRange.value);
        });
    }

    if (collabModalEl) {
        collabModalEl.querySelectorAll(".js-modal-progress-preset").forEach((btn) => {
            btn.addEventListener("click", () => {
                commitModalProgress(btn.dataset.val);
            });
        });
    }

    if (taskModalStartDateInput) {
        taskModalStartDateInput.addEventListener("change", () => {
            const newStart = taskModalStartDateInput.value;
            if (!newStart) {
                if (currentModalTask) taskModalStartDateInput.value = currentModalTask.start_date;
                return;
            }
            const payload = { start_date: newStart };
            if (taskModalDueDateInput) {
                taskModalDueDateInput.min = newStart;
                if (taskModalDueDateInput.value && taskModalDueDateInput.value < newStart) {
                    taskModalDueDateInput.value = newStart;
                    payload.due_date = newStart;
                }
            }
            patchModalTask(payload, false);
        });
    }

    if (taskModalDueDateInput) {
        taskModalDueDateInput.addEventListener("change", () => {
            const newDue = taskModalDueDateInput.value;
            if (!newDue) {
                if (currentModalTask) taskModalDueDateInput.value = currentModalTask.due_date;
                return;
            }
            if (taskModalStartDateInput && taskModalStartDateInput.value && newDue < taskModalStartDateInput.value) {
                if (typeof window.showCrmToast === "function") {
                    window.showCrmToast("Срок сдачи не может быть раньше даты начала.", "warning");
                }
                if (currentModalTask) taskModalDueDateInput.value = currentModalTask.due_date;
                return;
            }
            patchModalTask({ due_date: newDue }, false);
        });
    }

    if (taskModalSaveBtn) {
        taskModalSaveBtn.addEventListener("click", async () => {
            if (!currentModalTask) return;
            const titleVal = taskModalTitleInput ? taskModalTitleInput.value.trim() : currentModalTask.title;
            if (!titleVal) {
                if (typeof window.showCrmToast === "function") {
                    window.showCrmToast("Название задачи не может быть пустым.", "warning");
                }
                return;
            }
            const patch = collectDirtyTextFields();
            if (taskModalProjectSelect && String(taskModalProjectSelect.value) !== String(currentModalTask.project_id || "")) {
                patch.project_id = taskModalProjectSelect.value;
            }
            if (taskModalAssigneeSelect && String(taskModalAssigneeSelect.value) !== String(currentModalTask.assignee_id)) {
                patch.assignee_id = taskModalAssigneeSelect.value;
            }
            if (taskModalPrioritySelect && taskModalPrioritySelect.value !== currentModalTask.priority) {
                patch.priority = taskModalPrioritySelect.value;
            }
            if (taskModalStatusSelect && taskModalStatusSelect.value !== currentModalTask.status) {
                patch.status = taskModalStatusSelect.value;
            }
            if (taskModalProgressRange && parseInt(taskModalProgressRange.value, 10) !== Number(currentModalTask.progress)) {
                patch.progress = parseInt(taskModalProgressRange.value, 10);
            }
            if (taskModalStartDateInput && taskModalStartDateInput.value && taskModalStartDateInput.value !== currentModalTask.start_date) {
                patch.start_date = taskModalStartDateInput.value;
            }
            if (taskModalDueDateInput && taskModalDueDateInput.value && taskModalDueDateInput.value !== currentModalTask.due_date) {
                patch.due_date = taskModalDueDateInput.value;
            }

            if (Object.keys(patch).length > 0) {
                await patchModalTask(patch, true);
            } else {
                setModalSaveBadge("saved", "Сохранено ✓");
                if (typeof window.showCrmToast === "function") {
                    window.showCrmToast("Все изменения сохранены", "success");
                }
            }
        });
    }

    if (taskModalDeleteBtn) {
        taskModalDeleteBtn.addEventListener("click", async () => {
            if (!activeCollabTaskId) return;
            if (!window.confirm(`Удалить задачу #${activeCollabTaskId}?`)) return;
            try {
                const resp = await fetch(`/api/tasks/${activeCollabTaskId}`, {
                    method: "DELETE",
                    credentials: "same-origin",
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) {
                    if (typeof window.showCrmToast === "function") {
                        window.showCrmToast(data.error || "Не удалось удалить задачу.", "danger");
                    }
                    return;
                }
                const delId = data.deleted_id;
                const inst = bootstrap.Modal.getInstance(collabModalEl);
                if (inst) inst.hide();

                const delPayload = { deleted_id: delId, dependency_links: data.dependency_links || [] };
                if (typeof window.onLiveTaskTableEvent === "function") {
                    window.onLiveTaskTableEvent("task_deleted", delPayload, delId);
                }
                if (typeof window.onLiveKanbanEvent === "function") {
                    window.onLiveKanbanEvent("task_deleted", delPayload, delId);
                }
                if (typeof window.onLiveGanttEvent === "function") {
                    window.onLiveGanttEvent("task_deleted", delPayload, delId);
                }
                if (window.crmCalendarInstance && typeof window.crmCalendarInstance.refetchEvents === "function") {
                    window.crmCalendarInstance.refetchEvents();
                }
                if (typeof window.onLiveDashboardEvent === "function") {
                    window.onLiveDashboardEvent("task_deleted", delPayload);
                }
                if (typeof window.showCrmToast === "function") {
                    window.showCrmToast(`Задача #${delId} удалена`, "info");
                }
            } catch (_) {}
        });
    }

    if (taskModalAddDepForm) {
        taskModalAddDepForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            if (!activeCollabTaskId || !taskModalPredSelect || !taskModalPredSelect.value) return;
            const predId = taskModalPredSelect.value;
            try {
                const resp = await fetch("/api/tasks/dependencies", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    credentials: "same-origin",
                    body: JSON.stringify({
                        predecessor_id: predId,
                        successor_id: activeCollabTaskId,
                        auto_align: true,
                    }),
                });
                const data = await resp.json();
                if (!resp.ok || !data.ok) {
                    if (typeof window.showCrmToast === "function") {
                        window.showCrmToast(data.error || "Не удалось создать связь.", "danger");
                    }
                    return;
                }
                await refreshOpenTaskDetails(true);
                const depPayload = {
                    updated_tasks: data.updated_tasks || [],
                    dependency_links: data.dependency_links || [],
                };
                if (typeof window.onLiveGanttEvent === "function") {
                    window.onLiveGanttEvent("dep_created", depPayload, data.dependency?.id);
                }
                if (typeof window.showCrmToast === "function") {
                    window.showCrmToast("Связь между задачами создана", "success");
                }
            } catch (_) {}
        });
    }

    if (taskModalLinksList) {
        taskModalLinksList.addEventListener("click", async (e) => {
            const delBtn = e.target.closest(".js-modal-del-dep");
            if (!delBtn) return;
            const depId = delBtn.getAttribute("data-dep-id");
            if (!depId) return;
            try {
                const resp = await fetch(`/api/tasks/dependencies/${depId}`, {
                    method: "DELETE",
                    credentials: "same-origin",
                });
                const data = await resp.json();
                if (resp.ok && data.ok) {
                    await refreshOpenTaskDetails(true);
                    const depPayload = {
                        deleted_id: data.deleted_id,
                        updated_tasks: data.updated_tasks || [],
                        dependency_links: data.dependency_links || [],
                    };
                    if (typeof window.onLiveGanttEvent === "function") {
                        window.onLiveGanttEvent("dep_deleted", depPayload, depId);
                    }
                    if (typeof window.showCrmToast === "function") {
                        window.showCrmToast("Связь удалена", "info");
                    }
                }
            } catch (_) {}
        });
    }

    // Единый обработчик клика по любой кнопке или кликабельной задаче ([data-open-task] / [data-open-collab-task])
    document.addEventListener("click", (e) => {
        const trigger = e.target.closest("[data-open-task], [data-open-collab-task]");
        if (trigger) {
            e.preventDefault();
            e.stopPropagation();
            const tid = trigger.getAttribute("data-open-task") || trigger.getAttribute("data-open-collab-task");
            window.openTaskModal(tid);
        }
    });

    // Автооткрытие задачи, если передано ?edit_task=ID или ?task=ID
    try {
        const urlParams = new URLSearchParams(window.location.search);
        const autoTaskId = urlParams.get("edit_task") || urlParams.get("task");
        if (autoTaskId && parseInt(autoTaskId, 10) > 0) {
            setTimeout(() => window.openTaskModal(autoTaskId), 40);
        }
    } catch (_) {}

    if (collabAddChecklistForm) {
        collabAddChecklistForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            if (!activeCollabTaskId || !collabChecklistInput) return;
            const title = collabChecklistInput.value.trim();
            if (!title) return;
            collabChecklistInput.value = "";
            try {
                const resp = await fetch(`/api/tasks/${activeCollabTaskId}/checklist`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    credentials: "same-origin",
                    body: JSON.stringify({ title }),
                });
                const data = await resp.json();
                if (resp.ok && data.ok) {
                    renderCollabChecklist(data.checklist);
                    if (data.task && typeof window.syncTaskCollabCounters === "function") {
                        window.syncTaskCollabCounters(data.task);
                    }
                }
            } catch (_) {}
        });
    }

    if (collabChecklistContainer) {
        collabChecklistContainer.addEventListener("change", async (e) => {
            const cb = e.target.closest(".js-collab-chk-toggle");
            if (!cb) return;
            const itemId = cb.getAttribute("data-chk-id");
            if (!itemId) return;
            try {
                const resp = await fetch(`/api/tasks/checklist/${itemId}/toggle`, {
                    method: "PATCH",
                    credentials: "same-origin",
                });
                const data = await resp.json();
                if (resp.ok && data.ok) {
                    renderCollabChecklist(data.checklist);
                    if (data.task && typeof window.syncTaskCollabCounters === "function") {
                        window.syncTaskCollabCounters(data.task);
                    }
                }
            } catch (_) {}
        });

        collabChecklistContainer.addEventListener("click", async (e) => {
            const delBtn = e.target.closest(".js-collab-chk-del");
            if (!delBtn) return;
            const itemId = delBtn.getAttribute("data-chk-id");
            if (!itemId) return;
            try {
                const resp = await fetch(`/api/tasks/checklist/${itemId}`, {
                    method: "DELETE",
                    credentials: "same-origin",
                });
                const data = await resp.json();
                if (resp.ok && data.ok) {
                    renderCollabChecklist(data.checklist);
                    if (data.task && typeof window.syncTaskCollabCounters === "function") {
                        window.syncTaskCollabCounters(data.task);
                    }
                }
            } catch (_) {}
        });
    }

    async function submitCollabComment() {
        if (!activeCollabTaskId || !collabCommentInput) return;
        const bodyText = collabCommentInput.value.trim();
        if (!bodyText) return;
        collabCommentInput.value = "";
        try {
            const resp = await fetch(`/api/tasks/${activeCollabTaskId}/comments`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                credentials: "same-origin",
                body: JSON.stringify({ body: bodyText }),
            });
            const data = await resp.json();
            if (resp.ok && data.ok) {
                if (collabCommentsContainer) {
                    const placeholder = collabCommentsContainer.querySelector(".text-center");
                    if (placeholder) placeholder.remove();
                    if (!collabCommentsContainer.querySelector(`[data-comment-id="${data.comment.id}"]`)) {
                        const existing = Array.from(collabCommentsContainer.querySelectorAll("[data-comment-id]"));
                        if (existing.length === 0) {
                            renderCollabComments([data.comment]);
                        } else {
                            const c = data.comment;
                            const bg = escapeHtml(c.author_avatar_bg || "#dbeafe");
                            const fg = escapeHtml(c.author_avatar_fg || "#1e40af");
                            const div = document.createElement("div");
                            div.className = "collab-comment-bubble is-own";
                            div.dataset.commentId = String(c.id);
                            div.innerHTML = `
                                <div class="d-flex justify-content-between align-items-center mb-1 gap-2">
                                    <div class="d-flex align-items-center gap-1 min-w-0">
                                        <span class="avatar-circle flex-shrink-0" style="width: 20px; height: 20px; font-size: 0.6rem; background-color: ${bg}; color: ${fg};">
                                            ${escapeHtml(c.author_initials || "?")}
                                        </span>
                                        <span class="fw-semibold text-truncate" style="font-size: 0.75rem;">${escapeHtml(c.author_name)}</span>
                                    </div>
                                    <span class="text-muted flex-shrink-0" style="font-size: 0.68rem;">${escapeHtml(c.created_at || "")}</span>
                                </div>
                                <div class="small text-dark" style="white-space: pre-wrap;">${escapeHtml(c.body)}</div>
                            `;
                            collabCommentsContainer.appendChild(div);
                            collabCommentsContainer.scrollTop = collabCommentsContainer.scrollHeight;
                            if (collabCommentsCount) {
                                collabCommentsCount.textContent = String(existing.length + 1);
                            }
                        }
                    }
                }
                if (data.task && typeof window.syncTaskCollabCounters === "function") {
                    window.syncTaskCollabCounters(data.task);
                }
            }
        } catch (_) {}
    }

    if (collabAddCommentForm) {
        collabAddCommentForm.addEventListener("submit", (e) => {
            e.preventDefault();
            submitCollabComment();
        });
    }
    if (collabCommentInput) {
        collabCommentInput.addEventListener("keydown", (e) => {
            if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                submitCollabComment();
            }
        });
    }

    // ==================== 4. ОБРАБОТКА ВХОДЯЩИХ LIVE-СОБЫТИЙ ====================
    function handleIncomingEvent(ev) {
        if (!ev || !ev.id) return;
        const evId = Number(ev.id);
        if (processedIds.has(evId)) return;
        processedIds.add(evId);
        if (evId > cursor) cursor = evId;

        const isSelf = Number(ev.actor_id) === currentUserId;
        const payload = ev.payload || {};

        // Добавляем в живую ленту
        ev.__fresh = true;
        feedEvents.unshift(ev);
        if (feedEvents.length > 60) feedEvents.pop();
        if (isDrawerOpen) {
            renderActivityFeed();
        } else if (!isSelf) {
            unreadCount += 1;
            updateUnreadBadge();
        }

        if (!isSelf && ev.summary && typeof window.showCrmToast === "function") {
            window.showCrmToast(ev.summary, "info");
        }

        // Обновляем открытую единую карточку задачи в реальном времени
        if (activeCollabTaskId) {
            const targetTaskId = Number(payload.task_id || ev.entity_id || 0);
            if (ev.event_type === "task_deleted" && Number(payload.deleted_id || ev.entity_id) === activeCollabTaskId) {
                const inst = bootstrap.Modal.getInstance(collabModalEl);
                if (inst) inst.hide();
                if (!isSelf && typeof window.showCrmToast === "function") {
                    window.showCrmToast("Открытая задача была удалена", "warning");
                }
            } else if (ev.event_type === "dep_created" || ev.event_type === "dep_deleted") {
                refreshOpenTaskDetails(true);
            } else if (targetTaskId === activeCollabTaskId) {
                if (ev.event_type === "task_comment_added" && payload.comment && collabCommentsContainer) {
                    if (!collabCommentsContainer.querySelector(`[data-comment-id="${payload.comment.id}"]`)) {
                        const placeholder = collabCommentsContainer.querySelector(".text-center");
                        if (placeholder) placeholder.remove();
                        const c = payload.comment;
                        const isOwn = Number(c.author_id) === currentUserId;
                        const bg = escapeHtml(c.author_avatar_bg || "#dbeafe");
                        const fg = escapeHtml(c.author_avatar_fg || "#1e40af");
                        const div = document.createElement("div");
                        div.className = `collab-comment-bubble ${isOwn ? "is-own" : ""}`;
                        div.dataset.commentId = String(c.id);
                        div.innerHTML = `
                            <div class="d-flex justify-content-between align-items-center mb-1 gap-2">
                                <div class="d-flex align-items-center gap-1 min-w-0">
                                    <span class="avatar-circle flex-shrink-0" style="width: 20px; height: 20px; font-size: 0.6rem; background-color: ${bg}; color: ${fg};">
                                        ${escapeHtml(c.author_initials || "?")}
                                    </span>
                                    <span class="fw-semibold text-truncate" style="font-size: 0.75rem;">${escapeHtml(c.author_name)}</span>
                                </div>
                                <span class="text-muted flex-shrink-0" style="font-size: 0.68rem;">${escapeHtml(c.created_at || "")}</span>
                            </div>
                            <div class="small text-dark" style="white-space: pre-wrap;">${escapeHtml(c.body)}</div>
                        `;
                        collabCommentsContainer.appendChild(div);
                        collabCommentsContainer.scrollTop = collabCommentsContainer.scrollHeight;
                        const cnt = collabCommentsContainer.querySelectorAll("[data-comment-id]").length;
                        if (collabCommentsCount) collabCommentsCount.textContent = String(cnt);
                    }
                }
                if (ev.event_type === "task_checklist_updated" && Array.isArray(payload.checklist)) {
                    renderCollabChecklist(payload.checklist);
                }
                if (payload.task_inline) {
                    applyCollabTaskHeader(payload.task_inline);
                    if (ev.event_type === "task_updated") {
                        populateModalFormFields(payload.task_inline, false);
                    }
                }
            } else if (Array.isArray(payload.related_inline)) {
                const matchRel = payload.related_inline.find((rt) => Number(rt.id) === activeCollabTaskId);
                if (matchRel) {
                    applyCollabTaskHeader(matchRel);
                    populateModalFormFields(matchRel, false);
                }
            }
        }

        if (payload.task_inline && typeof window.syncTaskCollabCounters === "function") {
            window.syncTaskCollabCounters(payload.task_inline);
        }

        if (typeof window.onLiveGanttEvent === "function") {
            window.onLiveGanttEvent(ev.event_type, payload, ev.entity_id);
        }
        if (typeof window.onLiveTaskTableEvent === "function") {
            window.onLiveTaskTableEvent(ev.event_type, payload, ev.entity_id);
        }
        if (typeof window.onLiveKanbanEvent === "function") {
            window.onLiveKanbanEvent(ev.event_type, payload, ev.entity_id);
        }
        if (typeof window.onLiveProjectEvent === "function") {
            window.onLiveProjectEvent(ev.event_type, payload, ev.entity_id);
        }
        if (window.crmCalendarInstance && typeof window.crmCalendarInstance.refetchEvents === "function") {
            window.crmCalendarInstance.refetchEvents();
        }
        if (typeof window.onLiveDashboardEvent === "function") {
            window.onLiveDashboardEvent(ev.event_type, payload);
        }
        if (typeof window.onLiveFinanceEvent === "function") {
            window.onLiveFinanceEvent(ev.event_type, payload, ev.entity_id);
        }
    }

    // ==================== 5. SSE + POLLING FALLBACK ====================
    async function pollOnce() {
        try {
            const resp = await fetch(`/api/live/poll?since=${cursor}`, { credentials: "same-origin" });
            if (!resp.ok) {
                setConnectionMode("offline");
                return;
            }
            const data = await resp.json();
            if (data.ok && Array.isArray(data.events)) {
                data.events.forEach(handleIncomingEvent);
                if (typeof data.cursor === "number" && data.cursor > cursor) {
                    cursor = data.cursor;
                }
            }
        } catch (_) {
            setConnectionMode("offline");
        }
    }

    function startPollingFallback() {
        setConnectionMode("polling");
        if (pollTimer) return;
        pollTimer = setInterval(pollOnce, 2000);
    }

    function stopPollingFallback() {
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
    }

    function connectSSE() {
        if (!window.EventSource) {
            startPollingFallback();
            return;
        }
        eventSource = new EventSource(`/api/live/stream?since=${cursor}`);
        eventSource.addEventListener("hello", (e) => {
            stopPollingFallback();
            setConnectionMode("sse");
            try {
                const info = JSON.parse(e.data);
                if (typeof info.cursor === "number" && info.cursor > cursor) {
                    cursor = info.cursor;
                }
            } catch (_) {}
        });
        eventSource.addEventListener("crm_update", (e) => {
            try {
                handleIncomingEvent(JSON.parse(e.data));
            } catch (_) {}
        });
        eventSource.onerror = () => {
            startPollingFallback();
        };
    }

    window.__liveSyncCursor = () => cursor;
    window.__liveSyncPollOnce = pollOnce;

    sendPresenceHeartbeat();
    presenceTimer = setInterval(sendPresenceHeartbeat, 18000);
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) {
            sendPresenceHeartbeat();
            pollOnce();
        }
    });

    window.addEventListener("pagehide", () => {
        if (eventSource) {
            eventSource.close();
            eventSource = null;
        }
        stopPollingFallback();
    });

    connectSSE();
})();
