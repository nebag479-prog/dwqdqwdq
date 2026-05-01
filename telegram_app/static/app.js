(function () {
  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) {
    try {
      tg.ready();
      tg.expand();
      if (tg.themeParams && tg.themeParams.bg_color) {
        document.body.style.background = tg.themeParams.bg_color;
      }
    } catch (e) {
      console.warn(e);
    }
  }

  const $ = (id) => document.getElementById(id);

  const fmtUsdt = (v) => {
    if (v >= 1) return v.toFixed(2);
    if (v >= 0.01) return v.toFixed(4);
    return v.toFixed(6);
  };

  const fmtStars = (v) => {
    v = Number(v) || 0;
    if (Number.isInteger(v)) return v.toLocaleString("ru-RU");
    // Show up to 4 fractional digits, dropping trailing zeros so we never
    // render an awkward "12,3000". `100,5` stays `100,5`, `100,1234` stays
    // `100,1234`, `100,12345` becomes `100,1235` (toFixed rounds).
    const s = v.toFixed(4).replace(/\.?0+$/, "");
    const [intPart, decPart] = s.split(".");
    const grouped = Number(intPart).toLocaleString("ru-RU");
    return decPart ? `${grouped},${decPart}` : grouped;
  };

  const state = {
    user: null,
    starUsdt: null,
    inviteUrl: "",
    activeTab: "home",
    isAdmin: false,
    initData: "",
    withdraw: { method: "xrocket_ton" },
    admin: {
      activeTab: "users",
      users: [],
      tasks: [],
      promos: [],
      contests: [],
      editingUserId: null,
      editingUser: null,
      editingTaskId: null,
      editingContestId: null,
      userSearchTimer: null,
      userSort: "last_seen",
      withdrawals: [],
      wdStatus: "pending",
      wdSelected: null,
      contestDetail: null,
    },
    contests: [],
    transactions: [],
    plinko: { busy: false },
  };

  // Withdrawal limits / conversion
  const W_MIN = { xrocket_ton: 200, telegram_stars: 50 };
  const STARS_PER_TON = 200;

  function tasksTotal(u) {
    return (u.tasks_type1 || 0) + (u.tasks_type2 || 0) + (u.tasks_type3 || 0);
  }

  function setAvatar(user) {
    const tgUser = (tg && tg.initDataUnsafe && tg.initDataUnsafe.user) || {};
    const photoUrl = tgUser.photo_url;
    const initial = (user.name || "?").trim().charAt(0).toUpperCase();
    const wrap = $("avatar");
    wrap.innerHTML = "";
    if (photoUrl) {
      const img = document.createElement("img");
      img.src = photoUrl;
      img.alt = user.name || "";
      img.onerror = () => {
        wrap.innerHTML = "";
        wrap.textContent = initial;
      };
      wrap.appendChild(img);
    } else {
      wrap.textContent = initial;
    }
  }

  function renderBalance() {
    const u = state.user || {};
    const stars = u.balance || 0;
    $("balance").textContent = fmtStars(stars);
    if (state.starUsdt != null) {
      const usdt = stars * state.starUsdt;
      $("balanceUsdt").textContent = fmtUsdt(usdt);
      $("rateNote").textContent = `1 ★ ≈ $${state.starUsdt.toFixed(3)} (Fragment)`;
    } else {
      $("balanceUsdt").textContent = "—";
      $("rateNote").textContent = "Загрузка курса…";
    }
  }

  function renderUser(user) {
    state.user = user;
    $("userName").textContent = user.name || "Пользователь";
    setAvatar(user);
    $("tasksTotal").textContent = tasksTotal(user).toLocaleString("ru-RU");
    $("adstar").textContent = (user.coins || 0).toLocaleString("ru-RU");
    $("referrals").textContent = (user.referrals || 0).toLocaleString("ru-RU");
    renderBalance();
  }

  function renderInviteLink(url) {
    state.inviteUrl = url || "";
    $("inviteLink").textContent = state.inviteUrl || "ссылка появится после первого открытия в Telegram";
    const enabled = !!state.inviteUrl;
    $("shareBtn").disabled = !enabled;
    $("copyBtn").disabled = !enabled;
  }

  function renderFriends(data) {
    const count = data.count || 0;
    $("frCount").textContent = count.toLocaleString("ru-RU");
    $("frBonus").textContent = (data.total_bonus_stars || 0).toLocaleString("ru-RU");
    $("frEarned").textContent = (
      data.total_friend_earnings_stars || 0
    ).toLocaleString("ru-RU");

    if (data.invite_url) renderInviteLink(data.invite_url);

    const list = $("friendsList");
    list.innerHTML = "";
    if (!count) {
      const empty = document.createElement("div");
      empty.className = "friends-empty";
      empty.textContent =
        "Пока никого нет. Поделитесь ссылкой, чтобы пригласить первого друга!";
      list.appendChild(empty);
      return;
    }

    for (const f of data.friends) {
      const initial = (f.name || "?").trim().charAt(0).toUpperCase();
      const usdt =
        state.starUsdt != null
          ? ` (≈ $${fmtUsdt(f.stars_earned * state.starUsdt)})`
          : "";
      const row = document.createElement("div");
      row.className = "friend";
      row.innerHTML = `
        <div class="friend__avatar">${initial}</div>
        <div class="friend__body">
          <div class="friend__name"></div>
          <div class="friend__sub">Заданий: <b>${f.completed_tasks || 0}</b></div>
        </div>
        <div class="friend__nums">
          <div class="friend__earn">★ ${(f.stars_earned || 0).toLocaleString("ru-RU")}${usdt}</div>
          <div class="friend__bonus">+ ★ ${(f.bonus_to_me || 0).toLocaleString("ru-RU")} вам</div>
        </div>
      `;
      row.querySelector(".friend__name").textContent = f.name || "Друг";
      list.appendChild(row);
    }
  }

  function showWelcome(name) {
    $("welcomeName").textContent = name ? `, ${name.split(" ")[0]}` : "";
    $("welcome").classList.remove("hidden");
  }

  function hideWelcome() {
    $("welcome").classList.add("hidden");
  }

  function welcomeKey(userId) {
    return `welcome_seen_${userId || "guest"}`;
  }

  function setTab(tab) {
    state.activeTab = tab;
    document
      .querySelectorAll(".tab")
      .forEach((t) =>
        t.classList.toggle("tab--active", t.dataset.tab === tab),
      );
    $("view-home").classList.toggle("hidden", tab !== "home");
    $("view-tasks").classList.toggle("hidden", tab !== "tasks");
    $("view-friends").classList.toggle("hidden", tab !== "friends");
    $("view-games").classList.toggle("hidden", tab !== "games");
    const subLabels = { friends: "Друзья", tasks: "Задания", games: "Игры" };
    $("profileSub").textContent = subLabels[tab] || "Главная";

    if (tab === "friends") loadFriends();
    if (tab === "tasks") loadTasks();
    if (tab === "games") loadContests();
    if (tab === "home") loadTransactions();
  }

  document.querySelectorAll("[data-goto]").forEach((el) => {
    el.addEventListener("click", () => {
      const target = el.dataset.goto;
      if (!target) return;
      setTab(target);
      try { window.scrollTo({ top: 0, behavior: "smooth" }); } catch (_) {}
    });
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.disabled) return;
      setTab(btn.dataset.tab);
    });
  });

  $("welcomeBtn").addEventListener("click", () => {
    hideWelcome();
    try {
      const uid = (state.user && state.user.id) || "guest";
      localStorage.setItem(welcomeKey(uid), "1");
    } catch (e) {}
  });

  // ---------- Withdraw modal ----------
  function setMethod(method) {
    state.withdraw.method = method;
    document.querySelectorAll(".method__btn").forEach((b) => {
      b.classList.toggle(
        "method__btn--active",
        b.dataset.method === method,
      );
    });
    updateConvert();
    updateHint();
  }

  function updateHint() {
    const m = state.withdraw.method;
    if (m === "xrocket_ton") {
      $("wHint").textContent =
        "Минимум для вывода в xRocket — 200 ★. Перевод в TON по курсу " +
        STARS_PER_TON +
        " ★ = 1 TON.";
    } else {
      $("wHint").textContent =
        "Минимум для перевода в Telegram Stars — 50 ★. Звёзды поступят на ваш аккаунт Telegram.";
    }
  }

  function updateConvert() {
    const stars = parseInt($("wAmount").value, 10) || 0;
    const m = state.withdraw.method;
    let main = "—",
      usd = "";
    if (stars > 0) {
      if (m === "xrocket_ton") {
        const ton = stars / STARS_PER_TON;
        main = `${ton.toFixed(4)} TON`;
        if (state.starUsdt != null) {
          usd = `≈ $${fmtUsdt(stars * state.starUsdt)}`;
        }
      } else {
        main = `${stars.toLocaleString("ru-RU")} ★`;
        if (state.starUsdt != null) {
          usd = `≈ $${fmtUsdt(stars * state.starUsdt)}`;
        }
      }
    }
    $("wConvert").textContent = main;
    $("wConvertUsd").textContent = usd;
  }

  function showWithdrawError(msg) {
    const el = $("wError");
    if (msg) {
      el.textContent = msg;
      el.classList.remove("hidden");
    } else {
      el.classList.add("hidden");
    }
  }

  function openWithdraw() {
    const bal = (state.user && state.user.balance) || 0;
    $("wAvail").textContent = bal.toLocaleString("ru-RU");
    $("wAmount").value = "";
    $("wAmount").max = bal;
    showWithdrawError("");
    setMethod(state.withdraw.method);
    updateConvert();
    $("withdrawModal").classList.remove("hidden");
  }

  function closeWithdraw() {
    $("withdrawModal").classList.add("hidden");
  }

  $("withdrawBtn").addEventListener("click", () => {
    if (tg && tg.HapticFeedback) {
      try {
        tg.HapticFeedback.impactOccurred("light");
      } catch (e) {}
    }
    openWithdraw();
  });
  $("withdrawClose").addEventListener("click", closeWithdraw);
  document
    .querySelector("#withdrawModal .modal__backdrop")
    .addEventListener("click", closeWithdraw);

  document.querySelectorAll(".method__btn").forEach((b) => {
    b.addEventListener("click", () => setMethod(b.dataset.method));
  });

  document.querySelectorAll(".quick__btn").forEach((b) => {
    b.addEventListener("click", () => {
      const bal = (state.user && state.user.balance) || 0;
      const pct = parseInt(b.dataset.pct, 10);
      $("wAmount").value = Math.floor((bal * pct) / 100);
      updateConvert();
      showWithdrawError("");
    });
  });

  $("wAmount").addEventListener("input", () => {
    updateConvert();
    showWithdrawError("");
  });

  $("withdrawSubmit").addEventListener("click", async () => {
    const stars = parseInt($("wAmount").value, 10) || 0;
    const method = state.withdraw.method;
    const bal = (state.user && state.user.balance) || 0;
    if (stars <= 0) {
      showWithdrawError("Введите сумму вывода.");
      return;
    }
    if (stars > bal) {
      showWithdrawError("Недостаточно средств на балансе.");
      return;
    }
    if (stars < W_MIN[method]) {
      showWithdrawError(
        `Минимальная сумма для этого способа — ${W_MIN[method]} ★.`,
      );
      return;
    }
    const uid = state.user && state.user.id;
    if (!uid) {
      showWithdrawError("Откройте приложение через Telegram, чтобы делать вывод.");
      return;
    }

    const btn = $("withdrawSubmit");
    btn.disabled = true;
    const oldText = btn.textContent;
    btn.textContent = "Отправка…";
    try {
      const resp = await fetch("/api/withdraw", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: uid, method, stars }),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        showWithdrawError(data.detail || data.error || "Не удалось создать заявку.");
        btn.disabled = false;
        btn.textContent = oldText;
        return;
      }
      // Server already deducted the balance — reflect it in the UI right away
      // so the user sees the new balance without reopening the app. We also
      // refresh the recent operations list to show the new "withdraw_request".
      if (data.user) {
        renderUser(data.user);
      } else if (state.user) {
        state.user.balance = Math.max(0, (state.user.balance || 0) - stars);
        renderUser(state.user);
      }
      try { loadTransactions(); } catch (_) {}
      closeWithdraw();
      const msg =
        method === "xrocket_ton"
          ? `Заявка на вывод ${stars.toLocaleString("ru-RU")} ★ в xRocket принята.`
          : `Заявка на перевод ${stars.toLocaleString("ru-RU")} ★ в Telegram Stars принята.`;
      if (tg && tg.showPopup) {
        try {
          tg.showPopup({
            title: "Заявка принята",
            message: msg + " Обработка занимает до 24 часов.",
            buttons: [{ type: "default", text: "Хорошо" }],
          });
        } catch (e) {
          alert(msg);
        }
      } else {
        alert(msg);
      }
    } catch (e) {
      showWithdrawError("Ошибка соединения, попробуйте ещё раз.");
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
  });

  // ----- Watch ad: AdsGram + Taddy, alternated by the server --------------
  // The server (/api/ad/start) decides which network to show, alternating
  // AdsGram <-> Taddy and refusing past the per-network daily limit (30).
  // After the SDK confirms the ad was watched, the client calls
  // /api/ad/claim, which atomically credits the reward (0.07-0.08 ★ +
  // 1-10 ADSTAR), logs a transaction, and counts the view as a completed
  // task (so it contributes to the 25-task gate for the free spin).
  const ADSGRAM_BLOCK_ID = "29101";
  let __adControllerAdsgram = null;

  function getAdsgramController() {
    if (__adControllerAdsgram) return __adControllerAdsgram;
    try {
      if (window.Adsgram && typeof window.Adsgram.init === "function") {
        __adControllerAdsgram = window.Adsgram.init({ blockId: ADSGRAM_BLOCK_ID });
      }
    } catch (e) {
      console.warn("AdsGram init failed:", e);
    }
    return __adControllerAdsgram;
  }

  async function showAdsgramAd() {
    const ctl = getAdsgramController();
    if (!ctl || typeof ctl.show !== "function") {
      return { watched: false, reason: "unavailable" };
    }
    try {
      const result = await ctl.show();
      return { watched: !!(result && result.done), result };
    } catch (e) {
      return { watched: false, reason: "error", error: e };
    }
  }

  // Helper: wrap any SDK call (promise or callback) with a timeout.
  function sdkPromise(fn, timeoutMs) {
    return new Promise((resolve, reject) => {
      const t = setTimeout(
        () => reject(new Error("SDK timeout")),
        timeoutMs || 30000
      );
      const done = (v) => { clearTimeout(t); resolve(v); };
      const fail = (e) => { clearTimeout(t); reject(e); };
      try {
        const r = fn(done, fail);   // pass callbacks so sync SDKs can use them
        if (r && typeof r.then === "function") r.then(done, fail);
      } catch (e) {
        fail(e);
      }
    });
  }

  // Interpret the raw return value of an SDK call as {watched, result}.
  function sdkResult(out) {
    if (out == null) return { watched: false, reason: "no-result" };
    if (out === true) return { watched: true, result: out };
    if (out === false) return { watched: false, reason: "skipped" };
    if (out.error || out.err)
      return { watched: false, reason: out.error || out.err };
    const ok =
      out.done === true  || out.success === true ||
      out.completed === true || out.watched === true ||
      out.rewarded === true  || out.reward === true;
    return { watched: ok, result: out };
  }

  async function showTaddyAd() {
    // Taddy SDK may surface as Taddy (capital T) or taddy (lowercase).
    const T = window.Taddy || window.taddy;
    if (!T) return { watched: false, reason: "unavailable" };

    // Methods to try in order — both promise-style and callback-style.
    const tryFns = [
      "showRewardedVideo", "showRewardedAd", "showRewarded",
      "showInterstitial", "showAd", "show",
    ];
    for (const fn of tryFns) {
      if (typeof T[fn] !== "function") continue;
      try {
        const out = await sdkPromise((resolve, reject) => {
          // Callback-style variant (some Taddy versions):
          const cbOut = T[fn]({
            onComplete: () => resolve({ rewarded: true }),
            onSkip:     () => resolve({ rewarded: false }),
            onError:    (e) => reject(e),
            onClose:    () => resolve({ rewarded: false }),
            pubId: "b22a700e2ec5f5d793f4a941fb3e2e68",
          });
          // If the method returned a thenable, let sdkPromise handle it.
          return cbOut;
        });
        return sdkResult(out);
      } catch (e) {
        // Might have failed because the options object wasn't accepted —
        // try again with no arguments (promise-only API).
        try {
          const out = await sdkPromise(() => T[fn]());
          return sdkResult(out);
        } catch (e2) {
          console.warn("Taddy", fn, "failed:", e2);
        }
      }
    }
    return { watched: false, reason: "no-method" };
  }

  async function showRichadsAd() {
    // RichAds TelegramAdsController is stored at window.__richAdsCtrl.
    // Also try the original window.TelegramAdsController (may be the instance).
    const ctrl = window.__richAdsCtrl || window.TelegramAdsController;
    if (!ctrl || typeof ctrl !== "object") return { watched: false, reason: "unavailable" };

    // Methods to try in order.
    const tryFns = ["showAd", "show", "showRewarded", "displayAd", "start"];
    for (const fn of tryFns) {
      if (typeof ctrl[fn] !== "function") continue;
      try {
        const out = await sdkPromise((resolve, reject) => {
          // Callback-style variant:
          const cbOut = ctrl[fn]({
            onComplete: () => resolve({ rewarded: true }),
            onSuccess:  () => resolve({ success: true }),
            onSkip:     () => resolve({ rewarded: false }),
            onClose:    () => resolve({ rewarded: false }),
            onError:    (e) => reject(e),
          });
          return cbOut;
        });
        return sdkResult(out);
      } catch (_e) {
        // Try without arguments:
        try {
          const out = await sdkPromise(() => ctrl[fn]());
          return sdkResult(out);
        } catch (e2) {
          console.warn("RichAds", fn, "failed:", e2);
        }
      }
    }
    return { watched: false, reason: "no-method" };
  }

  async function showAdByNetwork(network) {
    if (network === "adsgram") return showAdsgramAd();
    if (network === "taddy")   return showTaddyAd();
    if (network === "richads") return showRichadsAd();
    return { watched: false, reason: "unknown" };
  }

  function refreshMe() {
    const uid = state.user && state.user.id;
    if (!uid) return;
    fetch("/api/me/" + uid)
      .then((r) => r.json())
      .then((u) => { if (u && u.id) renderUser(u); })
      .catch(() => {});
  }

  function refreshSpinStatusIfVisible() {
    // If the spin tab is currently rendered, refresh its task counter so
    // the user immediately sees "X/25 заданий сегодня" tick up.
    if (typeof renderSpinStatus === "function") {
      try { renderSpinStatus(); } catch (e) {}
    }
    const uid = state.user && state.user.id;
    if (uid && typeof loadSpinStatus === "function") {
      try { loadSpinStatus(); } catch (e) {}
    }
  }

  function showAdPopup(title, message) {
    if (tg && tg.showPopup) {
      try {
        tg.showPopup({
          title, message,
          buttons: [{ type: "default", text: "Ок" }],
        });
        return;
      } catch (e) {}
    }
    alert(message);
  }

  $("watchBtn").addEventListener("click", async () => {
    if (tg && tg.HapticFeedback) {
      try { tg.HapticFeedback.impactOccurred("medium"); } catch (e) {}
    }
    const btn = $("watchBtn");
    if (btn.disabled) return;
    const oldText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Загрузка...";

    // 1) Ask the server which network to show next.
    let startData = null;
    try {
      const r = await fetch("/api/ad/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ initData: state.initData || "" }),
      });
      startData = await r.json().catch(() => ({}));
      if (!r.ok) startData = startData || { ok: false };
    } catch (e) {
      startData = { ok: false, reason: "network" };
    }

    if (!startData || !startData.ok) {
      btn.disabled = false;
      btn.textContent = oldText;
      const msg = (startData && startData.message)
        || "Не удалось загрузить рекламу. Попробуйте позже.";
      showAdPopup("Не получилось", msg);
      return;
    }

    const network = startData.network;
    const NET_LABELS = { adsgram: "AdsGram", taddy: "Taddy", richads: "RichAds" };
    const NET_SEQUENCE = ["adsgram", "taddy", "richads"];

    // Build enabled map from the server's response — never try disabled providers.
    const enabledMap = {
      adsgram:  startData.adsgram_enabled  !== false,
      taddy:    startData.taddy_enabled    !== false,
      richads:  startData.richads_enabled  !== false,
    };

    btn.textContent = "Реклама…";

    // 2) Try providers in sequence starting from the server-chosen one.
    //    Only try providers that are enabled according to the server.
    //    Stop as soon as one successfully shows an ad.
    let outcome = { watched: false, reason: "unavailable" };
    let chosenNetwork = null;
    const startIdx = NET_SEQUENCE.indexOf(network);

    for (let i = 0; i < NET_SEQUENCE.length; i++) {
      const net = NET_SEQUENCE[(startIdx + i) % NET_SEQUENCE.length];
      if (!enabledMap[net]) continue;          // skip disabled providers
      btn.textContent = `${NET_LABELS[net] || net}…`;
      outcome = await showAdByNetwork(net);
      if (outcome.watched) {
        chosenNetwork = net;
        break;
      }
      // Not watched — move to next enabled provider only if the first choice
      // was truly unavailable (SDK missing / no inventory). If the user
      // explicitly skipped/closed the ad, stop here so the rotation stays
      // honest.
      if (outcome.reason === "skipped" || outcome.reason === "error") break;
    }

    if (!outcome.watched) {
      btn.disabled = false;
      btn.textContent = oldText;
      if (tg && tg.HapticFeedback) {
        try { tg.HapticFeedback.notificationOccurred("warning"); } catch (e) {}
      }
      const msg = (outcome.reason === "unavailable" || outcome.reason === "no-method")
        ? "Сейчас нет доступной рекламы. Попробуйте позже."
        : "Реклама не была досмотрена до конца — награда не начислена.";
      showAdPopup("Не получилось", msg);
      return;
    }

    const netLabel = NET_LABELS[chosenNetwork] || chosenNetwork;

    // 4) Tell the server to credit the reward.
    btn.textContent = "Начисляем…";
    let claim = null;
    try {
      const r = await fetch("/api/ad/claim", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          initData: state.initData || "",
          network: chosenNetwork,
        }),
      });
      claim = await r.json().catch(() => ({}));
      if (!r.ok) claim = claim || { ok: false };
    } catch (e) {
      claim = { ok: false, reason: "network" };
    }

    btn.disabled = false;
    btn.textContent = oldText;

    if (!claim || !claim.ok) {
      const msg = (claim && claim.message)
        || "Не удалось зачислить награду. Попробуйте ещё раз.";
      showAdPopup("Ошибка", msg);
      return;
    }

    // 5) Reflect new balance in the UI immediately, then refresh from server.
    if (state.user) {
      if (typeof claim.balance === "number") state.user.balance = claim.balance;
      if (typeof claim.coins === "number") state.user.coins = claim.coins;
      renderUser(state.user);
    }
    refreshMe();
    refreshSpinStatusIfVisible();

    if (tg && tg.HapticFeedback) {
      try { tg.HapticFeedback.notificationOccurred("success"); } catch (e) {}
    }
    const stars = Number(claim.stars_awarded || 0);
    const adstar = Number(claim.adstar_awarded || 0);
    const claimedNet = claim.network || network;
    const todayKey = `${claimedNet}_today`;
    const todayCount = Number(claim[todayKey] || 0);
    const left = Math.max(0, Number(claim.daily_limit || 30) - todayCount);
    showAdPopup(
      "Награда зачислена!",
      `Спасибо за просмотр (${netLabel}).\n` +
      `+${stars.toFixed(4)} ★ и +${adstar} ADSTAR.\n` +
      `Сегодня в ${netLabel}: ${todayCount}/${claim.daily_limit || 30} (осталось ${left}).`,
    );
  });

  $("shareBtn").addEventListener("click", () => {
    if (!state.inviteUrl) return;
    const text =
      "Присоединяйся! Выполняй задания и получай звёзды Telegram. " +
      "Бонус за регистрацию по моей ссылке.";
    const shareUrl =
      "https://t.me/share/url?url=" +
      encodeURIComponent(state.inviteUrl) +
      "&text=" +
      encodeURIComponent(text);
    if (tg && tg.openTelegramLink) {
      try {
        tg.openTelegramLink(shareUrl);
        return;
      } catch (e) {}
    }
    window.open(shareUrl, "_blank");
  });

  $("copyBtn").addEventListener("click", async () => {
    if (!state.inviteUrl) return;
    let ok = false;
    try {
      await navigator.clipboard.writeText(state.inviteUrl);
      ok = true;
    } catch (e) {
      const ta = document.createElement("textarea");
      ta.value = state.inviteUrl;
      document.body.appendChild(ta);
      ta.select();
      try {
        ok = document.execCommand("copy");
      } catch (err) {}
      document.body.removeChild(ta);
    }
    if (tg && tg.HapticFeedback) {
      try {
        tg.HapticFeedback.notificationOccurred(ok ? "success" : "error");
      } catch (e) {}
    }
    const btn = $("copyBtn");
    const old = btn.textContent;
    btn.textContent = ok ? "Скопировано ✓" : "Не удалось";
    setTimeout(() => {
      btn.textContent = old;
    }, 1500);
  });

  // ---------- Tasks ----------
  async function loadTasks() {
    const list = $("tasksList");
    const uid = state.user && state.user.id;
    if (!uid) {
      list.innerHTML =
        '<div class="tasks-empty">Откройте приложение через Telegram, чтобы увидеть задания.</div>';
      return;
    }
    try {
      const r = await fetch(`/api/tasks/${uid}`);
      if (!r.ok) throw new Error("http " + r.status);
      const data = await r.json();
      renderTasks(data.tasks || []);
    } catch (e) {
      console.warn("tasks fetch failed", e);
      list.innerHTML =
        '<div class="tasks-empty">Не удалось загрузить задания.</div>';
    }
  }

  function renderTasks(tasks) {
    const list = $("tasksList");
    list.innerHTML = "";
    if (!tasks.length) {
      list.innerHTML =
        '<div class="tasks-empty">Заданий пока нет. Загляните позже.</div>';
      return;
    }
    for (const t of tasks) {
      const card = document.createElement("div");
      card.className = "task" + (t.completed ? " task--done" : "");
      const reward = `★ ${fmtStars(t.reward_stars)}`;
      card.innerHTML = `
        <div class="task__head">
          <div class="task__title"></div>
          <div class="task__reward">${reward}</div>
        </div>
        <div class="task__desc"></div>
        <div class="task__bonus">+ 1–10 ADSTAR случайно</div>
        <div class="task__actions">
          <a class="btn btn--ghost task__open" target="_blank" rel="noopener">Перейти</a>
          <button class="btn btn--primary task__check">Проверить</button>
        </div>
        <div class="task__msg hidden"></div>
      `;
      card.querySelector(".task__title").textContent = t.title;
      card.querySelector(".task__desc").textContent = t.description;
      const openBtn = card.querySelector(".task__open");
      openBtn.href = t.url;
      openBtn.addEventListener("click", (ev) => {
        if (tg && tg.openTelegramLink && /^https:\/\/t\.me\//.test(t.url)) {
          ev.preventDefault();
          try { tg.openTelegramLink(t.url); } catch (_) { window.open(t.url, "_blank"); }
        }
      });
      const checkBtn = card.querySelector(".task__check");
      const msg = card.querySelector(".task__msg");
      if (t.completed) {
        checkBtn.disabled = true;
        checkBtn.textContent = "Выполнено ✓";
        msg.classList.remove("hidden");
        msg.classList.add("task__msg--ok");
        msg.textContent = "Задание уже выполнено.";
      }
      checkBtn.addEventListener("click", () =>
        verifyTask(t, card, checkBtn, msg),
      );
      list.appendChild(card);
    }
  }

  async function verifyTask(task, card, btn, msg) {
    const uid = state.user && state.user.id;
    if (!uid) return;
    btn.disabled = true;
    const oldText = btn.textContent;
    btn.textContent = "Проверяем…";
    msg.classList.add("hidden");
    try {
      const r = await fetch("/api/tasks/check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: uid, task_key: task.key }),
      });
      const data = await r.json();
      if (!r.ok) {
        msg.textContent = data.detail || "Ошибка проверки.";
        msg.classList.remove("hidden", "task__msg--ok");
        msg.classList.add("task__msg--err");
        btn.textContent = oldText;
        btn.disabled = false;
        return;
      }
      if (!data.ok) {
        msg.textContent = data.message || "Задание не выполнено.";
        msg.classList.remove("hidden", "task__msg--ok");
        msg.classList.add("task__msg--err");
        btn.textContent = "Проверить";
        btn.disabled = false;
        return;
      }
      if (data.user) renderUser(data.user);
      card.classList.add("task--done");
      btn.disabled = true;
      btn.textContent = "Выполнено ✓";
      const stars = data.stars_awarded;
      const adstar = data.adstar_awarded;
      msg.textContent = data.already_completed
        ? "Уже выполнено ранее."
        : `+ ★ ${fmtStars(stars)} и + ${adstar} ADSTAR начислены!`;
      msg.classList.remove("hidden", "task__msg--err");
      msg.classList.add("task__msg--ok");
      if (tg && tg.HapticFeedback) {
        try { tg.HapticFeedback.notificationOccurred("success"); } catch (_) {}
      }
    } catch (e) {
      msg.textContent = "Ошибка соединения, попробуйте ещё раз.";
      msg.classList.remove("hidden", "task__msg--ok");
      msg.classList.add("task__msg--err");
      btn.textContent = oldText;
      btn.disabled = false;
    }
  }

  async function fetchRate() {
    try {
      const r = await fetch("/api/rate");
      const data = await r.json();
      if (typeof data.star_usdt === "number") {
        state.starUsdt = data.star_usdt;
        renderBalance();
      }
    } catch (e) {
      console.warn("rate fetch failed", e);
    }
  }

  async function loadFriends() {
    const uid = state.user && state.user.id;
    if (!uid) {
      renderFriends({
        count: 0,
        total_bonus_stars: 0,
        total_friend_earnings_stars: 0,
        invite_url: state.inviteUrl,
        friends: [],
      });
      return;
    }
    try {
      const r = await fetch(`/api/friends/${uid}`);
      const data = await r.json();
      renderFriends(data);
    } catch (e) {
      console.warn("friends fetch failed", e);
    }
  }

  // ---------- Admin panel ----------
  function adminHeaders() {
    return {
      "Content-Type": "application/json",
      "X-Init-Data": state.initData || "",
    };
  }

  async function adminFetch(url, opts = {}) {
    const r = await fetch(url, {
      ...opts,
      headers: {
        ...adminHeaders(),
        ...(opts.headers || {}),
      },
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      const err = new Error(data.detail || "Ошибка запроса");
      err.status = r.status;
      throw err;
    }
    return data;
  }

  function setAdminTab(tab) {
    state.admin.activeTab = tab;
    document.querySelectorAll(".admin-tab").forEach((b) =>
      b.classList.toggle("admin-tab--active", b.dataset.adminTab === tab)
    );
    $("admin-users").classList.toggle("hidden", tab !== "users");
    $("admin-tasks").classList.toggle("hidden", tab !== "tasks");
    $("admin-promos").classList.toggle("hidden", tab !== "promos");
    $("admin-contests").classList.toggle("hidden", tab !== "contests");
    $("admin-games").classList.toggle("hidden", tab !== "games");
    $("admin-withdrawals").classList.toggle("hidden", tab !== "withdrawals");
    $("admin-ads").classList.toggle("hidden", tab !== "ads");
    if (tab === "users")        loadAdminUsers();
    if (tab === "tasks")        loadAdminTasks();
    if (tab === "promos")       loadAdminPromos();
    if (tab === "contests")     loadAdminContests();
    if (tab === "games")        loadAdminGames("spin");
    if (tab === "withdrawals")  loadAdminWithdrawals(state.admin.wdStatus || "pending");
    if (tab === "ads")          loadAdminAds();
  }

  function setAdminSubTab(sub) {
    state.admin.gameSub = sub;
    document.querySelectorAll(".admin-sub-tab").forEach(b =>
      b.classList.toggle("admin-sub-tab--active", b.dataset.subTab === sub)
    );
    ["spin","roulette","crash","plinko"].forEach(s =>
      $("admin-sub-" + s).classList.toggle("hidden", s !== sub)
    );
    if (sub === "spin")     loadAdminSpinStats();
    if (sub === "roulette") loadAdminRouletteStats();
    if (sub === "crash")    loadAdminCrashStats();
    if (sub === "plinko")   loadAdminPlinkoStats();
  }

  function loadAdminGames(defaultSub = "spin") {
    setAdminSubTab(defaultSub);
  }

  async function openAdmin() {
    if (!state.isAdmin) return;
    $("adminPanel").classList.remove("hidden");
    setAdminTab("users");
  }

  function closeAdmin() {
    $("adminPanel").classList.add("hidden");
  }

  async function loadAdminUsers(query = "") {
    const adminsEl = $("adminAdminsList");
    const plainEl  = $("adminPlainList");
    adminsEl.innerHTML = '<div class="admin__empty">Загрузка…</div>';
    plainEl.innerHTML  = '<div class="admin__empty">Загрузка…</div>';
    try {
      const sort = state.admin.userSort || "last_seen";
      const data = await adminFetch(
        `/api/admin/users?q=${encodeURIComponent(query)}&sort=${encodeURIComponent(sort)}`,
      );
      state.admin.users = data.users || [];
      renderAdminUsers();
    } catch (e) {
      const html = `<div class="admin__empty">Ошибка: ${e.message || "не удалось загрузить пользователей"}</div>`;
      adminsEl.innerHTML = html;
      plainEl.innerHTML  = "";
    }
  }

  function _userRow(u) {
    const initial = (u.name || "?").trim().charAt(0).toUpperCase();
    const handle = u.username ? `@${u.username}` : `id ${u.id}`;
    const adminBadge = u.is_env_admin
      ? '<span class="user-row__badge user-row__badge--env">владелец</span>'
      : (u.is_admin ? '<span class="user-row__badge user-row__badge--admin">админ</span>' : '');
    const refs = Number(u.referrals || 0);
    const refsBadge = `<span class="user-row__refs" title="Приглашённых пользователей">👥 ${refs.toLocaleString("ru-RU")}</span>`;
    const row = document.createElement("button");
    row.type = "button";
    row.className = "user-row";
    row.innerHTML = `
      <div class="user-row__avatar">${initial}</div>
      <div class="user-row__body">
        <div class="user-row__name"></div>
        <div class="user-row__sub"></div>
        <div class="user-row__meta">${refsBadge}</div>
      </div>
      <div class="user-row__nums">
        <div class="user-row__bal">★ ${fmtStars(u.balance || 0)}</div>
        <div class="user-row__coins">${(u.coins || 0).toLocaleString("ru-RU")} ADSTAR</div>
        ${adminBadge}
      </div>
    `;
    row.querySelector(".user-row__name").textContent = u.name || "Без имени";
    row.querySelector(".user-row__sub").textContent = handle;
    row.addEventListener("click", () => openUserEdit(u));
    return row;
  }

  function renderAdminUsers() {
    const adminsEl = $("adminAdminsList");
    const plainEl  = $("adminPlainList");
    adminsEl.innerHTML = "";
    plainEl.innerHTML  = "";
    const admins = state.admin.users.filter(u => u.is_admin || u.is_env_admin);
    const plain  = state.admin.users.filter(u => !(u.is_admin || u.is_env_admin));
    $("adminAdminsCount").textContent = admins.length;
    $("adminPlainCount").textContent  = plain.length;
    if (!admins.length) {
      adminsEl.innerHTML = '<div class="admin__empty">Пока нет администраторов.</div>';
    } else {
      for (const u of admins) adminsEl.appendChild(_userRow(u));
    }
    if (!plain.length) {
      plainEl.innerHTML = '<div class="admin__empty">Никого не нашли.</div>';
    } else {
      for (const u of plain) plainEl.appendChild(_userRow(u));
    }
  }

  function openUserEdit(user) {
    state.admin.editingUserId = user.id;
    state.admin.editingUser = user;
    const handle = user.username ? `@${user.username}` : `id ${user.id}`;
    $("userEditWho").textContent = `${user.name || "Без имени"} · ${handle}`;
    $("userEditBalance").value = Number(user.balance || 0);
    $("userEditCoins").value = Number(user.coins || 0);
    _renderAdminToggleButton(user);
    showError("userEditError", "");
    $("userEditModal").classList.remove("hidden");
  }

  function _renderAdminToggleButton(user) {
    const btn = $("userEditAdminToggle");
    const sub = $("userEditAdminSub");
    if (!btn) return;
    if (user.is_env_admin) {
      btn.disabled = true;
      btn.textContent = "Владелец (защищено)";
      btn.className = "btn btn--ghost user-edit-admin__btn user-edit-admin__btn--locked";
      sub.textContent = "Этот аккаунт защищён переменными окружения и не может быть изменён здесь.";
      return;
    }
    btn.disabled = false;
    if (user.is_admin) {
      btn.textContent = "Снять права администратора";
      btn.className = "btn btn--danger user-edit-admin__btn";
      sub.textContent = "Сейчас этот пользователь имеет полный доступ к админ-панели.";
    } else {
      btn.textContent = "Сделать администратором";
      btn.className = "btn btn--primary user-edit-admin__btn";
      sub.textContent = "Может управлять пользователями, заданиями, промокодами и конкурсами.";
    }
  }

  function closeUserEdit() {
    state.admin.editingUserId = null;
    $("userEditModal").classList.add("hidden");
  }

  function showError(id, msg) {
    const el = $(id);
    if (msg) {
      el.textContent = msg;
      el.classList.remove("hidden");
    } else {
      el.classList.add("hidden");
    }
  }

  $("userEditClose").addEventListener("click", closeUserEdit);
  document
    .querySelector("#userEditModal .modal__backdrop")
    .addEventListener("click", closeUserEdit);

  $("userEditSave").addEventListener("click", async () => {
    const uid = state.admin.editingUserId;
    if (!uid) return;
    const balance = Number($("userEditBalance").value);
    const coins = Number($("userEditCoins").value);
    if (!Number.isFinite(balance) || balance < 0) {
      showError("userEditError", "Баланс должен быть неотрицательным числом.");
      return;
    }
    if (!Number.isFinite(coins) || coins < 0 || !Number.isInteger(coins)) {
      showError("userEditError", "ADSTAR должен быть целым неотрицательным числом.");
      return;
    }
    const btn = $("userEditSave");
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "Сохранение…";
    try {
      await adminFetch(`/api/admin/users/${uid}`, {
        method: "POST",
        body: JSON.stringify({ balance, coins }),
      });
      closeUserEdit();
      // Refresh local state if it's the current user.
      if (state.user && state.user.id === uid) {
        state.user.balance = balance;
        state.user.coins = coins;
        renderUser(state.user);
      }
      loadAdminUsers($("adminUserSearch").value || "");
    } catch (e) {
      showError("userEditError", e.message || "Не удалось сохранить.");
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  });

  // ---- Admin: toggle admin role ----
  $("userEditAdminToggle").addEventListener("click", async () => {
    const u = state.admin.editingUser;
    if (!u || u.is_env_admin) return;
    const makeAdmin = !u.is_admin;
    const verb = makeAdmin ? "назначить администратором" : "снять права администратора";
    if (!window.confirm(`Точно ${verb} пользователя ${u.name || u.id}?`)) return;
    const btn = $("userEditAdminToggle");
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "Сохранение…";
    try {
      const res = await adminFetch(`/api/admin/users/${u.id}/admin`, {
        method: "POST",
        body: JSON.stringify({ is_admin: makeAdmin }),
      });
      u.is_admin = !!res.is_admin;
      _renderAdminToggleButton(u);
      // Refresh list so the user moves between groups.
      loadAdminUsers($("adminUserSearch").value || "");
    } catch (e) {
      showError("userEditError", e.message || "Не удалось изменить права.");
      btn.textContent = old;
    } finally {
      btn.disabled = false;
    }
  });

  // ---- Admin: tasks ----
  async function loadAdminTasks() {
    const list = $("adminTasksList");
    list.innerHTML = '<div class="admin__empty">Загрузка…</div>';
    try {
      const data = await adminFetch("/api/admin/tasks");
      state.admin.tasks = data.tasks || [];
      renderAdminTasks();
    } catch (e) {
      list.innerHTML = `<div class="admin__empty">Ошибка: ${
        e.message || "не удалось загрузить задания"
      }</div>`;
    }
  }

  function renderAdminTasks() {
    const list = $("adminTasksList");
    list.innerHTML = "";
    if (!state.admin.tasks.length) {
      list.innerHTML =
        '<div class="admin__empty">Заданий пока нет. Нажмите «Добавить задание».</div>';
      return;
    }
    for (const t of state.admin.tasks) {
      const card = document.createElement("div");
      card.className = "admin-task";
      const max = t.max_completions;
      const cnt = t.completions_count || 0;
      const limitLine =
        max != null
          ? `<div class="admin-task__limit">Выполнено: ${cnt} / ${max}</div>`
          : `<div class="admin-task__limit admin-task__limit--none">Без лимита</div>`;
      card.innerHTML = `
        <div class="admin-task__head">
          <div class="admin-task__title"></div>
          <div class="admin-task__reward">★ ${fmtStars(t.reward_stars)}</div>
        </div>
        <div class="admin-task__url"></div>
        ${limitLine}
        <div class="admin-task__actions">
          <button class="btn btn--ghost admin-task__edit">Редактировать</button>
          <button class="btn btn--danger admin-task__del">Удалить</button>
        </div>
      `;
      card.querySelector(".admin-task__title").textContent = t.title;
      card.querySelector(".admin-task__url").textContent = t.url;
      card
        .querySelector(".admin-task__edit")
        .addEventListener("click", () => openTaskEdit(t));
      card
        .querySelector(".admin-task__del")
        .addEventListener("click", () => confirmDeleteTask(t));
      list.appendChild(card);
    }
  }

  function openTaskEdit(task) {
    state.admin.editingTaskId = task ? task.id : null;
    $("taskEditTitle").textContent = task ? "Редактировать задание" : "Новое задание";
    $("taskEditName").value = task ? task.title || "" : "";
    $("taskEditUrl").value = task ? task.url || "" : "";
    $("taskEditReward").value = task ? task.reward_stars || 0 : "";
    $("taskEditDesc").value = task ? task.description || "" : "";
    $("taskEditLimit").value =
      task && task.max_completions != null ? task.max_completions : "";
    showError("taskEditError", "");
    $("taskEditModal").classList.remove("hidden");
  }

  function closeTaskEdit() {
    state.admin.editingTaskId = null;
    $("taskEditModal").classList.add("hidden");
  }

  $("taskEditClose").addEventListener("click", closeTaskEdit);
  document
    .querySelector("#taskEditModal .modal__backdrop")
    .addEventListener("click", closeTaskEdit);

  $("adminAddTaskBtn").addEventListener("click", () => openTaskEdit(null));

  $("taskEditSave").addEventListener("click", async () => {
    const title = $("taskEditName").value.trim();
    const url = $("taskEditUrl").value.trim();
    const reward = Number($("taskEditReward").value);
    const description = $("taskEditDesc").value.trim();
    const limitRaw = $("taskEditLimit").value.trim();
    let max_completions = null;
    if (limitRaw !== "") {
      const n = Number(limitRaw);
      if (!Number.isFinite(n) || !Number.isInteger(n) || n < 0) {
        showError("taskEditError", "Лимит должен быть целым неотрицательным числом или пустым.");
        return;
      }
      max_completions = n > 0 ? n : null;
    }
    if (!title) {
      showError("taskEditError", "Введите название задания.");
      return;
    }
    if (!url) {
      showError("taskEditError", "Введите ссылку для задания.");
      return;
    }
    if (!Number.isFinite(reward) || reward < 0) {
      showError("taskEditError", "Вознаграждение должно быть неотрицательным числом.");
      return;
    }
    const btn = $("taskEditSave");
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "Сохранение…";
    try {
      const id = state.admin.editingTaskId;
      const body = {
        title, url, reward_stars: reward, description,
        max_completions,
      };
      if (id) {
        await adminFetch(`/api/admin/tasks/${id}`, {
          method: "PUT",
          body: JSON.stringify(body),
        });
      } else {
        await adminFetch("/api/admin/tasks", {
          method: "POST",
          body: JSON.stringify(body),
        });
      }
      closeTaskEdit();
      loadAdminTasks();
    } catch (e) {
      showError("taskEditError", e.message || "Не удалось сохранить.");
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  });

  function confirmDeleteTask(task) {
    const ok = window.confirm(`Удалить задание «${task.title}»?`);
    if (!ok) return;
    deleteAdminTask(task.id);
  }

  async function deleteAdminTask(id) {
    try {
      await adminFetch(`/api/admin/tasks/${id}`, { method: "DELETE" });
      loadAdminTasks();
    } catch (e) {
      alert(e.message || "Не удалось удалить задание.");
    }
  }

  // ---- Admin: search & sort ----
  $("adminUserSearch").addEventListener("input", (ev) => {
    const q = ev.target.value;
    clearTimeout(state.admin.userSearchTimer);
    state.admin.userSearchTimer = setTimeout(() => loadAdminUsers(q), 200);
  });
  $("adminUserSort").addEventListener("change", (ev) => {
    state.admin.userSort = ev.target.value || "last_seen";
    loadAdminUsers($("adminUserSearch").value || "");
  });

  // ---- Admin: open/close ----
  $("adminBtn").addEventListener("click", openAdmin);
  $("adminClose").addEventListener("click", closeAdmin);
  document.querySelectorAll(".admin-tab").forEach((b) => {
    b.addEventListener("click", () => setAdminTab(b.dataset.adminTab));
  });
  document.querySelectorAll(".admin-sub-tab").forEach(b => {
    b.addEventListener("click", () => setAdminSubTab(b.dataset.subTab));
  });

  // ---- Admin: wipe all game data (Games tab) ----
  const resetGamesBtn = $("adminResetGamesBtn");
  if (resetGamesBtn) {
    resetGamesBtn.addEventListener("click", async () => {
      // Two-step confirmation: irreversible action.
      const ok1 = confirm(
        "Удалить ВСЮ историю игр (Spin, Рулетка, Crash, Plinko)?\n\n" +
        "Также будут удалены связанные записи в истории операций.\n" +
        "Балансы и счётчики пользователей не затрагиваются.\n\n" +
        "Действие необратимо."
      );
      if (!ok1) return;
      const ok2 = confirm("Точно? Подтвердите ещё раз.");
      if (!ok2) return;

      const original = resetGamesBtn.textContent;
      resetGamesBtn.disabled = true;
      resetGamesBtn.textContent = "Удаляю…";
      try {
        const res = await adminFetch("/api/admin/games/reset", { method: "POST" });
        const d = res.deleted || {};
        const total = Object.values(d).reduce((s, n) => s + (Number(n) || 0), 0);
        alert(`Готово. Удалено записей: ${total}`);
        // Refresh whichever sub-tab is currently visible so numbers go to 0.
        loadAdminGames(state.admin.gameSub || "spin");
      } catch (e) {
        alert("Ошибка: " + (e.message || "не удалось обнулить"));
      } finally {
        resetGamesBtn.disabled = false;
        resetGamesBtn.textContent = original;
      }
    });
  }

  // ---- Admin: promo codes ----
  async function loadAdminPromos() {
    const list = $("adminPromosList");
    list.innerHTML = '<div class="admin__empty">Загрузка…</div>';
    try {
      const data = await adminFetch("/api/admin/promos");
      state.admin.promos = data.promos || [];
      renderAdminPromos();
    } catch (e) {
      list.innerHTML = `<div class="admin__empty">Ошибка: ${
        e.message || "не удалось загрузить промокоды"
      }</div>`;
    }
  }

  function renderAdminPromos() {
    const list = $("adminPromosList");
    list.innerHTML = "";
    if (!state.admin.promos.length) {
      list.innerHTML =
        '<div class="admin__empty">Промокодов пока нет. Нажмите «Добавить промокод».</div>';
      return;
    }
    for (const p of state.admin.promos) {
      const max = p.max_uses;
      const used = p.uses_count || 0;
      const usesLine =
        max != null
          ? `Активаций: ${used} / ${max}`
          : `Активаций: ${used} (без лимита)`;
      const card = document.createElement("div");
      card.className = "admin-task";
      card.innerHTML = `
        <div class="admin-task__head">
          <div class="admin-task__title"></div>
          <div class="admin-task__reward">★ ${fmtStars(p.reward_stars || 0)} · ${(p.reward_adstar || 0).toLocaleString("ru-RU")} ADSTAR</div>
        </div>
        <div class="admin-task__limit"></div>
        <div class="admin-task__actions">
          <button class="btn btn--danger admin-task__del">Удалить</button>
        </div>
      `;
      card.querySelector(".admin-task__title").textContent = p.code;
      card.querySelector(".admin-task__limit").textContent = usesLine;
      card
        .querySelector(".admin-task__del")
        .addEventListener("click", () => confirmDeletePromo(p));
      list.appendChild(card);
    }
  }

  function openPromoEdit() {
    $("promoEditCode").value = "";
    $("promoEditStars").value = "";
    $("promoEditAdstar").value = "";
    $("promoEditUses").value = "";
    showError("promoEditError", "");
    $("promoEditModal").classList.remove("hidden");
  }

  function closePromoEdit() {
    $("promoEditModal").classList.add("hidden");
  }

  $("adminAddPromoBtn").addEventListener("click", openPromoEdit);
  $("promoEditClose").addEventListener("click", closePromoEdit);
  document
    .querySelector("#promoEditModal .modal__backdrop")
    .addEventListener("click", closePromoEdit);

  $("promoEditSave").addEventListener("click", async () => {
    const code = $("promoEditCode").value.trim();
    const stars = Number($("promoEditStars").value || 0);
    const adstar = Number($("promoEditAdstar").value || 0);
    const usesRaw = $("promoEditUses").value.trim();
    let max_uses = null;
    if (usesRaw !== "") {
      const n = Number(usesRaw);
      if (!Number.isFinite(n) || !Number.isInteger(n) || n < 0) {
        showError("promoEditError", "Лимит активаций должен быть целым неотрицательным числом или пустым.");
        return;
      }
      max_uses = n > 0 ? n : null;
    }
    if (!code) {
      showError("promoEditError", "Введите код.");
      return;
    }
    if (!Number.isFinite(stars) || stars < 0) {
      showError("promoEditError", "Награда ★ должна быть неотрицательным числом.");
      return;
    }
    if (!Number.isFinite(adstar) || adstar < 0 || !Number.isInteger(adstar)) {
      showError("promoEditError", "ADSTAR должно быть целым неотрицательным числом.");
      return;
    }
    if (stars === 0 && adstar === 0) {
      showError("promoEditError", "Укажите ★ или ADSTAR (хотя бы одно > 0).");
      return;
    }
    const btn = $("promoEditSave");
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "Сохранение…";
    try {
      await adminFetch("/api/admin/promos", {
        method: "POST",
        body: JSON.stringify({
          code,
          reward_stars: stars,
          reward_adstar: adstar,
          max_uses,
        }),
      });
      closePromoEdit();
      loadAdminPromos();
    } catch (e) {
      showError("promoEditError", e.message || "Не удалось сохранить.");
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  });

  function confirmDeletePromo(promo) {
    const ok = window.confirm(`Удалить промокод «${promo.code}»?`);
    if (!ok) return;
    deleteAdminPromo(promo.id);
  }

  async function deleteAdminPromo(id) {
    try {
      await adminFetch(`/api/admin/promos/${id}`, { method: "DELETE" });
      loadAdminPromos();
    } catch (e) {
      alert(e.message || "Не удалось удалить промокод.");
    }
  }

  // ---- Admin: contests ----
  async function loadAdminContests() {
    const list = $("adminContestsList");
    list.innerHTML = '<div class="admin__empty">Загрузка…</div>';
    try {
      const data = await adminFetch("/api/admin/contests");
      state.admin.contests = data.contests || [];
      renderAdminContests();
    } catch (e) {
      list.innerHTML = `<div class="admin__empty">Ошибка: ${e.message || "не удалось загрузить конкурсы"}</div>`;
    }
  }

  function renderAdminContests() {
    const list = $("adminContestsList");
    list.innerHTML = "";
    if (!state.admin.contests.length) {
      list.innerHTML = '<div class="admin__empty">Конкурсов пока нет. Нажмите «Создать конкурс».</div>';
      return;
    }
    for (const c of state.admin.contests) {
      const cnt = c.entries_count || 0;
      const lim = c.max_entries ? ` / ${c.max_entries}` : "";
      const statusBadge = c.status === "closed"
        ? '<span class="contest-status contest-status--closed">завершён</span>'
        : '<span class="contest-status contest-status--active">активен</span>';
      const card = document.createElement("div");
      card.className = "admin-task admin-contest";
      card.innerHTML = `
        <div class="admin-task__head">
          <div class="admin-task__title"></div>
          <div class="admin-task__reward">${c.entry_fee_adstar || 0} ADSTAR</div>
        </div>
        <div class="admin-contest__prize">🎁 <span></span></div>
        <div class="admin-task__limit">Участников: ${cnt}${lim} · ${statusBadge}</div>
        <div class="admin-task__actions">
          <button class="btn btn--ghost admin-contest__edit">Редактировать</button>
          <button class="btn btn--ghost admin-contest__toggle">${c.status === "closed" ? "Снова активный" : "Завершить"}</button>
          <button class="btn btn--danger admin-contest__del">Удалить</button>
        </div>
      `;
      card.querySelector(".admin-task__title").textContent = c.title || c.name || "";
      card.querySelector(".admin-contest__prize span").textContent = c.prize || "—";
      card.querySelector(".admin-contest__edit").addEventListener("click", () => openContestEdit(c));
      card.querySelector(".admin-contest__del").addEventListener("click", () => confirmDeleteContest(c));
      card.querySelector(".admin-contest__toggle").addEventListener("click", async () => {
        try {
          await adminFetch(`/api/admin/contests/${c.id}`, {
            method: "PUT",
            body: JSON.stringify({ status: c.status === "closed" ? "active" : "closed" }),
          });
          loadAdminContests();
        } catch (e) {
          alert(e.message || "Не удалось обновить.");
        }
      });
      list.appendChild(card);
    }
  }

  function openContestEdit(contest) {
    state.admin.editingContestId = contest ? contest.id : null;
    $("contestEditTitle").textContent = contest ? "Редактировать конкурс" : "Новый конкурс";
    $("contestEditName").value = contest ? (contest.title || contest.name || "") : "";
    $("contestEditDesc").value = contest ? contest.description || "" : "";
    $("contestEditPrize").value = contest ? contest.prize || "" : "";
    $("contestEditFee").value = contest ? (contest.entry_fee_adstar || 0) : "";
    $("contestEditLimit").value = contest && contest.max_entries ? contest.max_entries : "";
    showError("contestEditError", "");
    $("contestEditModal").classList.remove("hidden");
  }

  function closeContestEdit() {
    state.admin.editingContestId = null;
    $("contestEditModal").classList.add("hidden");
  }

  $("adminAddContestBtn").addEventListener("click", () => openContestEdit(null));
  $("contestEditClose").addEventListener("click", closeContestEdit);
  document
    .querySelector("#contestEditModal .modal__backdrop")
    .addEventListener("click", closeContestEdit);

  $("contestEditSave").addEventListener("click", async () => {
    const name = $("contestEditName").value.trim();
    const description = $("contestEditDesc").value.trim();
    const prize = $("contestEditPrize").value.trim();
    const fee = Number($("contestEditFee").value || 0);
    const limitRaw = $("contestEditLimit").value.trim();
    let max_entries = null;
    if (limitRaw !== "") {
      const n = Number(limitRaw);
      if (!Number.isFinite(n) || !Number.isInteger(n) || n < 0) {
        showError("contestEditError", "Лимит должен быть целым неотрицательным числом или пустым.");
        return;
      }
      max_entries = n > 0 ? n : null;
    }
    if (!name) { showError("contestEditError", "Введите название."); return; }
    if (!Number.isFinite(fee) || fee < 0 || !Number.isInteger(fee)) {
      showError("contestEditError", "Цена участия должна быть целым неотрицательным числом ADSTAR.");
      return;
    }
    const btn = $("contestEditSave");
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "Сохранение…";
    try {
      const id = state.admin.editingContestId;
      const body = {
        title: name,
        description,
        prize,
        entry_fee_adstar: fee,
        max_entries,
      };
      if (id) {
        await adminFetch(`/api/admin/contests/${id}`, { method: "PUT", body: JSON.stringify(body) });
      } else {
        await adminFetch("/api/admin/contests", { method: "POST", body: JSON.stringify(body) });
      }
      closeContestEdit();
      loadAdminContests();
    } catch (e) {
      showError("contestEditError", e.message || "Не удалось сохранить.");
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  });

  function confirmDeleteContest(c) {
    const ok = window.confirm(`Удалить конкурс «${c.title || c.name || ""}»?`);
    if (!ok) return;
    adminFetch(`/api/admin/contests/${c.id}`, { method: "DELETE" })
      .then(loadAdminContests)
      .catch(e => alert(e.message || "Не удалось удалить."));
  }

  // ---- User: contests ----
  async function loadContests() {
    const wrap = $("contestsList") || $("contestsSection");
    if (!wrap) return;
    wrap.innerHTML = '<div class="contests-empty">Загрузка конкурсов…</div>';
    try {
      const uid = state.user ? state.user.id : "";
      const r = await fetch("/api/contests?user_id=" + uid);
      if (!r.ok) throw new Error(r.status);
      const data = await r.json();
      state.contests = data.contests || [];
      renderContests();
    } catch (e) {
      wrap.innerHTML = '<div class="contests-empty">Не удалось загрузить конкурсы.</div>';
    }
  }

  function renderContests() {
    const wrap = $("contestsList") || $("contestsSection");
    if (!wrap) return;
    wrap.innerHTML = "";
    if (!state.contests.length) {
      wrap.innerHTML = '<div class="contests-empty">Конкурсов пока нет. Загляните позже!</div>';
      return;
    }
    for (const c of state.contests) {
      const card = document.createElement("div");
      card.className = "contest-card";
      const cnt = c.entries_count || 0;
      const lim = c.max_entries ? ` / ${c.max_entries}` : "";
      const closed = c.status === "closed";
      const full = c.max_entries && cnt >= c.max_entries;
      let btnHtml = "";
      if (c.joined) {
        btnHtml = '<button class="btn btn--ghost contest-card__btn" disabled>✅ Вы уже участвуете</button>';
      } else if (closed) {
        btnHtml = '<button class="btn btn--ghost contest-card__btn" disabled>Завершён</button>';
      } else if (full) {
        btnHtml = '<button class="btn btn--ghost contest-card__btn" disabled>Мест нет</button>';
      } else {
        btnHtml = `<button class="btn btn--primary contest-card__btn">Участвовать · ${c.entry_fee_adstar || 0} ADSTAR</button>`;
      }
      card.innerHTML = `
        <div class="contest-card__head">
          <div class="contest-card__title"></div>
          <div class="contest-card__prize">🎁 <span></span></div>
        </div>
        <div class="contest-card__desc"></div>
        <div class="contest-card__meta">
          <span>👥 ${cnt}${lim}</span>
          <span>💰 ${c.entry_fee_adstar || 0} ADSTAR</span>
        </div>
        ${btnHtml}
        <div class="contest-card__error hidden"></div>
      `;
      card.querySelector(".contest-card__title").textContent = c.title || c.name || "";
      card.querySelector(".contest-card__prize span").textContent = c.prize || "—";
      card.querySelector(".contest-card__desc").textContent = c.description || "";
      const btn = card.querySelector(".contest-card__btn");
      const errEl = card.querySelector(".contest-card__error");
      if (btn && !btn.disabled) {
        btn.addEventListener("click", async () => {
          if (!state.user || !state.user.id) return;
          btn.disabled = true;
          const old = btn.textContent;
          btn.textContent = "Записываем…";
          errEl.classList.add("hidden");
          try {
            const r = await fetch("/api/contests/join", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ contest_id: c.id, user_id: state.user.id }),
            });
            const data = await r.json();
            if (!data.ok) {
              errEl.textContent = data.message || "Не удалось присоединиться.";
              errEl.classList.remove("hidden");
              btn.disabled = false;
              btn.textContent = old;
              return;
            }
            if (state.user && data.new_coins !== undefined) {
              state.user.coins = data.new_coins;
              renderUser(state.user);
            }
            loadContests();
          } catch (_) {
            errEl.textContent = "Ошибка соединения.";
            errEl.classList.remove("hidden");
            btn.disabled = false;
            btn.textContent = old;
          }
        });
      }
      wrap.appendChild(card);
    }
  }

  // Contests UI on the user-facing games tab was removed by request;
  // contests are still managed from the admin panel.

  // ---- User: promo redeem ----
  function openPromoRedeem() {
    $("promoRedeemCode").value = "";
    showError("promoRedeemError", "");
    $("promoRedeemSuccess").classList.add("hidden");
    $("promoRedeemSuccess").textContent = "";
    $("promoRedeemModal").classList.remove("hidden");
  }
  function closePromoRedeem() {
    $("promoRedeemModal").classList.add("hidden");
  }
  $("promoBtn").addEventListener("click", openPromoRedeem);
  $("promoRedeemClose").addEventListener("click", closePromoRedeem);
  document
    .querySelector("#promoRedeemModal .modal__backdrop")
    .addEventListener("click", closePromoRedeem);

  $("promoRedeemBtn").addEventListener("click", async () => {
    const code = $("promoRedeemCode").value.trim();
    showError("promoRedeemError", "");
    $("promoRedeemSuccess").classList.add("hidden");
    if (!code) {
      showError("promoRedeemError", "Введите промокод.");
      return;
    }
    if (!state.user || !state.user.id) {
      showError("promoRedeemError", "Не удалось определить пользователя.");
      return;
    }
    const btn = $("promoRedeemBtn");
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "Активируем…";
    try {
      const resp = await fetch("/api/promo/redeem", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: state.user.id, code }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        throw new Error(data.detail || "Ошибка");
      }
      if (!data.ok) {
        showError("promoRedeemError", data.message || "Не удалось активировать.");
        return;
      }
      const stars = Number(data.stars_awarded || 0);
      const adstar = Number(data.adstar_awarded || 0);
      const parts = [];
      if (stars > 0) parts.push(`★ ${fmtStars(stars)}`);
      if (adstar > 0) parts.push(`${adstar.toLocaleString("ru-RU")} ADSTAR`);
      const msg = `Промокод активирован! Получено: ${parts.join(" + ") || "—"}`;
      const ok = $("promoRedeemSuccess");
      ok.textContent = msg;
      ok.classList.remove("hidden");
      if (data.user) renderUser(data.user);
    } catch (e) {
      showError("promoRedeemError", e.message || "Не удалось активировать.");
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  });

  // ===================== Check-in =====================

  const CHECKIN_REWARDS_CLIENT = {
    1: { stars: 0.2,  adstar: 0,   icon: "⭐" },
    2: { stars: 0,    adstar: 5,   icon: "💰" },
    3: { stars: 0.3,  adstar: 20,  icon: "⭐" },
    4: { stars: 0,    adstar: 30,  icon: "💰" },
    5: { stars: 0.4,  adstar: 0,   icon: "⭐" },
    6: { stars: 0,    adstar: 50,  icon: "💰" },
    7: { stars: 0.5,  adstar: 100, icon: "🏆" },
  };

  let checkinState = null;

  async function loadCheckin() {
    const uid = state.user && state.user.id;
    if (!uid) return;
    try {
      const r = await fetch(`/api/checkin/${uid}`);
      if (!r.ok) return;
      checkinState = await r.json();
      updateCheckinBadge();
    } catch (e) {
      console.warn("checkin load failed", e);
    }
  }

  function updateCheckinBadge() {
    if (checkinState && !checkinState.today_claimed) {
      $("checkinBadge").classList.remove("hidden");
    } else {
      $("checkinBadge").classList.add("hidden");
    }
  }

  function renderCheckinModal() {
    const container = $("checkinDays");
    container.innerHTML = "";
    if (!checkinState) return;

    const todayClaimed = checkinState.today_claimed;
    const streakDay = checkinState.streak_day || 0;        // real consecutive days
    const nextDay = checkinState.next_day || 1;             // cycle position 1..7
    // The cycle position of TODAY's reward (claimed or not):
    // - if claimed: today equals the current streak count → ((streak-1) % 7)+1
    // - if not claimed: today = the position the server says to claim next
    const todayCycle = todayClaimed
      ? (((streakDay - 1) % 7) + 1) || 1
      : nextDay;

    // Header stats: real consecutive day count + 7-day progress bar.
    const streakNumEl = $("checkinStreakNum");
    if (streakNumEl) streakNumEl.textContent = streakDay;
    const progressFill = $("checkinProgressFill");
    const progressText = $("checkinProgressText");
    if (progressFill && progressText) {
      const completed = todayClaimed ? todayCycle : Math.max(0, todayCycle - 1);
      const pct = Math.min(100, (completed / 7) * 100);
      progressFill.style.width = pct + "%";
      const left = Math.max(0, 7 - completed);
      progressText.textContent = left === 0
        ? "🏆 Недельный цикл пройден!"
        : `До недельного бонуса осталось дней: ${left}`;
    }

    for (let d = 1; d <= 7; d++) {
      const r = CHECKIN_REWARDS_CLIENT[d];
      const card = document.createElement("div");

      let cls = "checkin-day";
      if (todayClaimed) {
        if (d < todayCycle) cls += " checkin-day--claimed";
        else if (d === todayCycle) cls += " checkin-day--claimed checkin-day--today";
        else cls += " checkin-day--future";
      } else {
        if (d < todayCycle) cls += " checkin-day--claimed";
        else if (d === todayCycle) cls += " checkin-day--today";
        else cls += " checkin-day--future";
      }
      card.className = cls;

      const isClaimed = cls.includes("checkin-day--claimed");
      const parts = [];
      if (r.stars > 0) parts.push(`★${r.stars}`);
      if (r.adstar > 0) parts.push(`${r.adstar} AD`);

      card.innerHTML = `
        ${isClaimed ? '<span class="checkin-day__check">✓</span>' : ""}
        <div class="checkin-day__num">День ${d}</div>
        <div class="checkin-day__icon">${r.icon}</div>
        <div class="checkin-day__reward">${parts.join("<br>")}</div>
      `;
      container.appendChild(card);
    }

    const claimBtn = $("checkinClaimBtn");
    if (todayClaimed) {
      claimBtn.disabled = true;
      claimBtn.textContent = "✅ Уже получено сегодня";
    } else {
      claimBtn.disabled = false;
      claimBtn.textContent = "🎉 Получить награду";
    }
  }

  function openCheckin() {
    $("checkinError").classList.add("hidden");
    $("checkinModal").classList.remove("hidden");
    loadCheckin().then(renderCheckinModal);
  }

  function closeCheckin() {
    $("checkinModal").classList.add("hidden");
  }

  $("checkinBtn").addEventListener("click", () => {
    if (!state.user || !state.user.id) return;
    openCheckin();
  });
  $("checkinClose").addEventListener("click", closeCheckin);
  document.querySelector("#checkinModal .modal__backdrop")
    .addEventListener("click", closeCheckin);

  $("checkinClaimBtn").addEventListener("click", async () => {
    const uid = state.user && state.user.id;
    if (!uid) return;
    const btn = $("checkinClaimBtn");
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "Получаем…";
    $("checkinError").classList.add("hidden");
    try {
      const resp = await fetch("/api/checkin/claim", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: uid }),
      });
      const data = await resp.json();
      if (!data.ok) {
        if (data.reason === "already_claimed") {
          checkinState = { ...checkinState, today_claimed: true };
          renderCheckinModal();
          updateCheckinBadge();
          return;
        }
        $("checkinError").textContent = data.message || "Ошибка.";
        $("checkinError").classList.remove("hidden");
        btn.textContent = old;
        btn.disabled = false;
        return;
      }
      if (data.user) renderUser(data.user);
      checkinState = { ...checkinState, today_claimed: true, streak_day: data.streak_day };
      renderCheckinModal();
      updateCheckinBadge();
      if (tg && tg.HapticFeedback) {
        try { tg.HapticFeedback.notificationOccurred("success"); } catch (_) {}
      }
      const parts = [];
      if (data.stars > 0) parts.push(`★ ${fmtStars(data.stars)}`);
      if (data.adstar > 0) parts.push(`${data.adstar} ADSTAR`);
      if (tg && tg.showPopup) {
        try {
          tg.showPopup({
            title: `День ${data.streak_day} ✓`,
            message: `Получено: ${parts.join(" + ") || "—"}`,
            buttons: [{ type: "default", text: "Отлично!" }],
          });
        } catch (_) {}
      }
    } catch (e) {
      $("checkinError").textContent = "Ошибка соединения.";
      $("checkinError").classList.remove("hidden");
      btn.textContent = old;
      btn.disabled = false;
    }
  });

  // ===================== Bonus Spin =====================

  const SPIN_PRIZES_CLIENT = [
    { key: "star_001", label: "0.01★",  weight: 10.0  },
    { key: "star_002", label: "0.02★",  weight: 10.0  },
    { key: "star_005", label: "0.05★",  weight: 10.0  },
    { key: "star_01",  label: "0.1★",   weight: 10.0  },
    { key: "ads_10",   label: "10AD",   weight: 10.0  },
    { key: "ads_30",   label: "30AD",   weight: 10.0  },
    { key: "ads_50",   label: "50AD",   weight: 10.0  },
    { key: "ads_100",  label: "100AD",  weight: 10.0  },
    { key: "star_02",  label: "0.2★",   weight: 5.0   },
    { key: "star_03",  label: "0.3★",   weight: 3.0   },
    { key: "retry",    label: "🔄",     weight: 10.0  },
    { key: "star_1",   label: "1★",     weight: 0.1   },
    { key: "star_5",   label: "5★",     weight: 0.1   },
    { key: "star_10",  label: "10★",    weight: 0.1   },
    { key: "star_30",  label: "30★",    weight: 0.1   },
    { key: "star_50",  label: "50★",    weight: 0.01  },
    { key: "ads_250",  label: "250AD",  weight: 1.6   },
    { key: "jackpot",  label: "🎰",     weight: 0.09  },
  ];

  // TG Stars yellow — used wherever a ★ symbol is rendered.
  const TG_STAR_YELLOW = "#FFD700";

  // Slice color is picked by prize family so the wheel reads at a glance:
  // - star_*  → deep navy/purple background (lets the yellow ★ pop)
  // - ads_*   → cool teal/blue band
  // - retry   → muted gray
  // - jackpot → rich magenta/gold gradient
  const WHEEL_COLORS = [
    "#1f2960", "#2a3577", "#1a4870", "#1f6b8a", "#0f5e7e",
    "#2c3784", "#3a2c7a", "#5a2d7a", "#7a2762", "#3b1f6b",
    "#243368", "#1d4f8a", "#0e6e6e", "#2a5fa0", "#5b2d8a",
    "#1c2a72", "#0e6489", "#3d2475",
  ];

  // Per-key overrides — give certain prizes their own visual identity.
  const WHEEL_COLOR_BY_KEY = {
    retry:   "#3b3f4d",
    jackpot: "#b8128a",
    star_50: "#7a1f5b",
    star_30: "#5b1f7a",
    star_10: "#2d2a78",
    star_5:  "#1f3877",
    star_1:  "#1f4f8a",
  };

  let spinCurrentMode = "free";
  let spinWheelRotation = 0;
  let spinIsRunning = false;
  let spinState = null;
  let spinPrizeAngles = [];
  let spinWheelBuilt = false;

  function buildWheel(force) {
    const inner = $("spinWheelInner");
    // Building the wheel is expensive (large SVG, many gradients/filters).
    // Once built, just reuse it on subsequent opens — we only need to reset
    // the transform/transition.
    if (spinWheelBuilt && !force) {
      inner.style.transition = "none";
      inner.style.transform = `rotate(${spinWheelRotation}deg)`;
      return;
    }
    inner.innerHTML = "";
    inner.style.background = "none";
    inner.style.transition = "none";
    inner.style.transform = `rotate(${spinWheelRotation}deg)`;

    const size = 220;
    const cx = size / 2, cy = size / 2, r = size / 2 - 2;
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("width", size);
    svg.setAttribute("height", size);
    svg.setAttribute("viewBox", `0 0 ${size} ${size}`);
    svg.style.cssText = "display:block;width:100%;height:100%;overflow:visible";

    // ---- defs: gradients, glow filter, drop shadow ----
    const defs = document.createElementNS(svgNS, "defs");

    // Outer ring gradient — gold sheen
    const ringGrad = document.createElementNS(svgNS, "linearGradient");
    ringGrad.setAttribute("id", "wheelRingGrad");
    ringGrad.setAttribute("x1", "0"); ringGrad.setAttribute("y1", "0");
    ringGrad.setAttribute("x2", "0"); ringGrad.setAttribute("y2", "1");
    [
      ["0%",  "#ffe98a"],
      ["50%", "#f5b423"],
      ["100%","#a36b00"],
    ].forEach(([off, col]) => {
      const s = document.createElementNS(svgNS, "stop");
      s.setAttribute("offset", off); s.setAttribute("stop-color", col);
      ringGrad.appendChild(s);
    });
    defs.appendChild(ringGrad);

    // Subtle radial highlight overlaying every slice
    const sliceShade = document.createElementNS(svgNS, "radialGradient");
    sliceShade.setAttribute("id", "wheelSliceShade");
    sliceShade.setAttribute("cx", "50%"); sliceShade.setAttribute("cy", "50%");
    sliceShade.setAttribute("r", "50%");
    [
      ["0%",   "rgba(255,255,255,0.18)"],
      ["55%",  "rgba(255,255,255,0.04)"],
      ["100%", "rgba(0,0,0,0.30)"],
    ].forEach(([off, col]) => {
      const s = document.createElementNS(svgNS, "stop");
      s.setAttribute("offset", off); s.setAttribute("stop-color", col);
      sliceShade.appendChild(s);
    });
    defs.appendChild(sliceShade);

    // Jackpot special gradient — magenta → gold
    const jackpotGrad = document.createElementNS(svgNS, "radialGradient");
    jackpotGrad.setAttribute("id", "wheelJackpotGrad");
    jackpotGrad.setAttribute("cx", "50%"); jackpotGrad.setAttribute("cy", "50%");
    jackpotGrad.setAttribute("r", "70%");
    [
      ["0%",   "#ffd24a"],
      ["55%",  "#e8348a"],
      ["100%", "#7a0f57"],
    ].forEach(([off, col]) => {
      const s = document.createElementNS(svgNS, "stop");
      s.setAttribute("offset", off); s.setAttribute("stop-color", col);
      jackpotGrad.appendChild(s);
    });
    defs.appendChild(jackpotGrad);

    // Soft glow for star labels
    const glow = document.createElementNS(svgNS, "filter");
    glow.setAttribute("id", "wheelStarGlow");
    glow.setAttribute("x", "-50%"); glow.setAttribute("y", "-50%");
    glow.setAttribute("width", "200%"); glow.setAttribute("height", "200%");
    glow.innerHTML =
      '<feGaussianBlur stdDeviation="0.8" result="b"/>' +
      '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>';
    defs.appendChild(glow);

    svg.appendChild(defs);

    spinPrizeAngles = [];
    const equalArcDeg = 360 / SPIN_PRIZES_CLIENT.length;
    let cumDeg = 0;

    // First pass: slice fills
    SPIN_PRIZES_CLIENT.forEach((prize, i) => {
      const arcDeg = equalArcDeg;
      const startDeg = cumDeg;
      const endDeg = cumDeg + arcDeg;
      const centerDeg = cumDeg + arcDeg / 2;
      spinPrizeAngles.push({ key: prize.key, startDeg, endDeg, centerDeg, arcDeg });
      cumDeg = endDeg;

      const startRad = (startDeg - 90) * Math.PI / 180;
      const endRad   = (endDeg   - 90) * Math.PI / 180;
      const x1 = cx + r * Math.cos(startRad), y1 = cy + r * Math.sin(startRad);
      const x2 = cx + r * Math.cos(endRad),   y2 = cy + r * Math.sin(endRad);
      const largeArc = arcDeg > 180 ? 1 : 0;
      const color = WHEEL_COLOR_BY_KEY[prize.key] || WHEEL_COLORS[i % WHEEL_COLORS.length];
      const isJackpot = prize.key === "jackpot";

      const d = `M${cx} ${cy} L${x1} ${y1} A${r} ${r} 0 ${largeArc} 1 ${x2} ${y2} Z`;

      // Base slice color
      const path = document.createElementNS(svgNS, "path");
      path.setAttribute("d", d);
      path.setAttribute("fill", isJackpot ? "url(#wheelJackpotGrad)" : color);
      path.setAttribute("stroke", "#0d1018");
      path.setAttribute("stroke-width", "0.6");
      svg.appendChild(path);
    });

    // Second pass: subtle radial shading over the whole wheel for depth
    const shade = document.createElementNS(svgNS, "circle");
    shade.setAttribute("cx", cx); shade.setAttribute("cy", cy);
    shade.setAttribute("r", r);
    shade.setAttribute("fill", "url(#wheelSliceShade)");
    shade.setAttribute("pointer-events", "none");
    svg.appendChild(shade);

    // Third pass: labels (over shading) + per-slice star markers
    // Text is drawn RADIALLY (along the slice's bisector) so it has the full
    // length of the slice (~0.6 r ≈ 65 px) instead of being cramped into the
    // narrow chord (≈25 px) of a tangent layout.
    const ADSTAR_GOLD = "#ffce4a";
    SPIN_PRIZES_CLIENT.forEach((prize, i) => {
      const a = spinPrizeAngles[i];
      const arcDeg = a.arcDeg;
      if (arcDeg < 7) return;

      // Read direction: head should always face the rim. Rotate so the
      // local +X axis points outward along the bisector. For slices in the
      // upper-left + bottom half the text would appear upside-down — flip
      // the rotation and the X offset so it stays upright for the viewer.
      const upsideDown = a.centerDeg > 90 && a.centerDeg < 270;
      const rot = upsideDown ? a.centerDeg + 90 : a.centerDeg - 90;
      const textR = r * 0.62;
      const xOff = upsideDown ? -textR : textR;

      const g = document.createElementNS(svgNS, "g");
      g.setAttribute("transform", `translate(${cx}, ${cy}) rotate(${rot})`);

      const hasStar = prize.label.includes("★");
      // Strip the "AD" suffix on the wheel itself — the colour cues that
      // these are ADSTAR coins. Short labels fit comfortably in the slice.
      const adMatch = prize.label.match(/^(\d+)AD$/);
      const isAdstar = !!adMatch;

      const txt = document.createElementNS(svgNS, "text");
      txt.setAttribute("x", xOff);
      txt.setAttribute("y", 0);
      txt.setAttribute("text-anchor", "middle");
      txt.setAttribute("dominant-baseline", "middle");
      // Bigger font is now safe because we have radial space.
      const fontSize = arcDeg >= 16 ? 12 : 11;
      txt.setAttribute("font-size", String(fontSize));
      txt.setAttribute("font-weight", "800");
      txt.setAttribute("font-family", "system-ui, -apple-system, sans-serif");
      txt.setAttribute("paint-order", "stroke");
      txt.setAttribute("stroke", "rgba(0,0,0,0.55)");
      txt.setAttribute("stroke-width", "0.6");
      txt.setAttribute("letter-spacing", "-0.1");

      if (hasStar) {
        const m = prize.label.match(/^(.*?)(★+)$/);
        if (m) {
          if (m[1]) {
            const t1 = document.createElementNS(svgNS, "tspan");
            t1.setAttribute("fill", "#ffffff");
            t1.textContent = m[1];
            txt.appendChild(t1);
          }
          const t2 = document.createElementNS(svgNS, "tspan");
          t2.setAttribute("fill", TG_STAR_YELLOW);
          t2.setAttribute("filter", "url(#wheelStarGlow)");
          t2.textContent = m[2];
          txt.appendChild(t2);
        } else {
          txt.setAttribute("fill", TG_STAR_YELLOW);
          txt.textContent = prize.label;
        }
      } else if (isAdstar) {
        // Number + a small coin icon so ADSTAR slices read at a glance.
        const t1 = document.createElementNS(svgNS, "tspan");
        t1.setAttribute("fill", ADSTAR_GOLD);
        t1.textContent = adMatch[1];
        txt.appendChild(t1);
        const t2 = document.createElementNS(svgNS, "tspan");
        t2.setAttribute("fill", "#ffe9a8");
        t2.setAttribute("dx", "2");
        t2.setAttribute("font-size", String(Math.max(9, fontSize - 2)));
        t2.textContent = "🪙";
        txt.appendChild(t2);
      } else {
        txt.setAttribute("fill", "#ffffff");
        txt.textContent = prize.label;
      }
      g.appendChild(txt);
      svg.appendChild(g);
    });

    // Outer gold ring
    const ring = document.createElementNS(svgNS, "circle");
    ring.setAttribute("cx", cx); ring.setAttribute("cy", cy);
    ring.setAttribute("r", r - 1);
    ring.setAttribute("fill", "none");
    ring.setAttribute("stroke", "url(#wheelRingGrad)");
    ring.setAttribute("stroke-width", "3");
    svg.appendChild(ring);

    // Inner gold trim
    const trim = document.createElementNS(svgNS, "circle");
    trim.setAttribute("cx", cx); trim.setAttribute("cy", cy);
    trim.setAttribute("r", r - 6);
    trim.setAttribute("fill", "none");
    trim.setAttribute("stroke", "rgba(255,215,0,0.35)");
    trim.setAttribute("stroke-width", "0.7");
    svg.appendChild(trim);

    // Center hub — gold disc with star
    const hubBg = document.createElementNS(svgNS, "circle");
    hubBg.setAttribute("cx", cx); hubBg.setAttribute("cy", cy); hubBg.setAttribute("r", "16");
    hubBg.setAttribute("fill", "url(#wheelRingGrad)");
    hubBg.setAttribute("stroke", "#3a2a00");
    hubBg.setAttribute("stroke-width", "1.5");
    svg.appendChild(hubBg);

    const hubInner = document.createElementNS(svgNS, "circle");
    hubInner.setAttribute("cx", cx); hubInner.setAttribute("cy", cy); hubInner.setAttribute("r", "11");
    hubInner.setAttribute("fill", "#181b22");
    svg.appendChild(hubInner);

    const hubStar = document.createElementNS(svgNS, "text");
    hubStar.setAttribute("x", cx);
    hubStar.setAttribute("y", cy + 0.5);
    hubStar.setAttribute("text-anchor", "middle");
    hubStar.setAttribute("dominant-baseline", "middle");
    hubStar.setAttribute("fill", TG_STAR_YELLOW);
    hubStar.setAttribute("font-size", "14");
    hubStar.setAttribute("font-weight", "900");
    hubStar.setAttribute("filter", "url(#wheelStarGlow)");
    hubStar.textContent = "★";
    svg.appendChild(hubStar);

    inner.appendChild(svg);
    spinWheelBuilt = true;
  }

  async function loadSpinStatus() {
    const uid = state.user && state.user.id;
    if (!uid) return;
    try {
      const r = await fetch(`/api/spin/status/${uid}`);
      if (!r.ok) return;
      spinState = await r.json();
      updateSpinBadge();
    } catch (e) {
      console.warn("spin status failed", e);
    }
  }

  function updateSpinBadge() {
    if (spinState && spinState.free_spin_available) {
      $("spinBadge").classList.remove("hidden");
    } else {
      $("spinBadge").classList.add("hidden");
    }
  }

  function updateSpinStatusNote() {
    const note = $("spinStatusNote");
    if (!spinState) { note.textContent = ""; return; }
    if (spinCurrentMode === "free") {
      if (spinState.free_spin_used) {
        note.textContent = "Бесплатное вращение на сегодня использовано.";
      } else if (spinState.free_spin_available) {
        note.textContent = "✅ Бесплатное вращение доступно!";
      } else {
        note.textContent = `Нужно ещё ${spinState.tasks_needed} заданий (выполнено ${spinState.tasks_today}/25).`;
      }
    } else {
      if (spinState.paid_eligible) {
        note.textContent = `Стоимость: 10 ★ (Баланс: ★ ${fmtStars(spinState.balance)})`;
      } else {
        note.textContent = `Недостаточно звёзд. Нужно 10 ★.`;
      }
    }
  }

  function setSpinMode(mode) {
    spinCurrentMode = mode;
    $("spinModeFree").classList.toggle("spin-mode__btn--active", mode === "free");
    $("spinModePaid").classList.toggle("spin-mode__btn--active", mode === "paid");
    updateSpinStatusNote();
  }

  function openSpin() {
    $("spinResult").classList.add("hidden");
    $("spinResult").className = "spin-result hidden";
    $("spinError").classList.add("hidden");
    $("spinDoBtn").disabled = false;
    $("spinDoBtn").textContent = "🎰 Крутить!";
    $("spinModal").classList.remove("hidden");
    // Yield to the browser so the modal paints BEFORE we do the heavy SVG
    // build on first open. Subsequent opens reuse the cached wheel and are
    // effectively instant.
    requestAnimationFrame(() => buildWheel());
    // Fetch spin status in parallel; the note updates as soon as it lands.
    loadSpinStatus().then(updateSpinStatusNote);
  }

  function closeSpin() {
    $("spinModal").classList.add("hidden");
  }

  $("spinBtn").addEventListener("click", () => {
    if (!state.user || !state.user.id) return;
    openSpin();
  });
  $("spinClose").addEventListener("click", closeSpin);
  document.querySelector("#spinModal .modal__backdrop")
    .addEventListener("click", closeSpin);
  $("spinModeFree").addEventListener("click", () => setSpinMode("free"));
  $("spinModePaid").addEventListener("click", () => setSpinMode("paid"));

  $("spinDoBtn").addEventListener("click", async () => {
    if (spinIsRunning) return;
    const uid = state.user && state.user.id;
    if (!uid) return;

    spinIsRunning = true;
    $("spinDoBtn").disabled = true;
    $("spinError").classList.add("hidden");
    $("spinResult").classList.add("hidden");

    const inner = $("spinWheelInner");
    const startRot = spinWheelRotation;
    inner.style.transition = "none";
    inner.style.transform = `rotate(${startRot}deg)`;

    setTimeout(() => {
      inner.style.transition = "transform 1s linear";
      inner.style.transform = `rotate(${startRot + 720}deg)`;
    }, 20);

    try {
      const resp = await fetch("/api/spin/do", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: uid, spin_type: spinCurrentMode }),
      });
      const data = await resp.json();

      if (!data.ok) {
        setTimeout(() => {
          inner.style.transition = "transform 0.5s ease-out";
          inner.style.transform = `rotate(${startRot}deg)`;
          spinWheelRotation = startRot;
        }, 1050);
        setTimeout(() => {
          $("spinError").textContent = data.message || "Не удалось выполнить вращение.";
          $("spinError").classList.remove("hidden");
          spinIsRunning = false;
          $("spinDoBtn").disabled = false;
        }, 1600);
        return;
      }

      const prizeData = spinPrizeAngles.find(p => p.key === data.prize_key);
      const prizeCenter = prizeData ? prizeData.centerDeg : 0;
      const extraRotations = 360 * 6;
      const landingDelta = ((360 - prizeCenter) - (startRot % 360) + 720) % 360;
      const finalRot = startRot + extraRotations + (landingDelta || 360);
      spinWheelRotation = finalRot;

      setTimeout(() => {
        inner.style.transition = "none";
        inner.style.transform = `rotate(${startRot}deg)`;
        setTimeout(() => {
          inner.style.transition = "transform 5s cubic-bezier(0.17, 0.67, 0.12, 1.0)";
          inner.style.transform = `rotate(${finalRot}deg)`;
        }, 30);
      }, 1050);

      setTimeout(() => {
        if (data.user) renderUser(data.user);
        if (spinState) {
          if (spinCurrentMode === "free") spinState.free_spin_used = true;
          spinState.free_spin_available = false;
          if (data.user) spinState.balance = data.user.balance;
          updateSpinBadge();
          updateSpinStatusNote();
        }

        const resultEl = $("spinResult");
        const prizeEl = $("spinResultPrize");
        const subEl = $("spinResultSub");

        if (data.is_retry) {
          resultEl.className = "spin-result";
          prizeEl.textContent = "🔄 Повторная попытка!";
          subEl.textContent = "Покрутите ещё раз бесплатно!";
          spinIsRunning = false;
          $("spinDoBtn").disabled = false;
          $("spinDoBtn").textContent = "🔄 Крутить снова!";
        } else if (data.prize_key === "jackpot") {
          resultEl.className = "spin-result spin-result--jackpot";
          prizeEl.textContent = "🎰 JACKPOT! 🎰";
          const parts = [];
          if (data.stars > 0) parts.push(`★ ${fmtStars(data.stars)}`);
          if (data.adstar > 0) parts.push(`${data.adstar} ADSTAR`);
          subEl.textContent = `Вы выиграли: ${parts.join(" + ")}!`;
          spinIsRunning = false;
          $("spinDoBtn").disabled = false;
          $("spinDoBtn").textContent = "🎰 Крутить!";
        } else {
          resultEl.className = "spin-result spin-result--win";
          prizeEl.textContent = data.prize_label || "🎉";
          const parts = [];
          if (data.stars > 0) parts.push(`★ ${fmtStars(data.stars)}`);
          if (data.adstar > 0) parts.push(`${data.adstar} ADSTAR`);
          subEl.textContent = parts.length ? `+ ${parts.join(" + ")} начислено!` : "Начислено!";
          spinIsRunning = false;
          $("spinDoBtn").disabled = false;
          $("spinDoBtn").textContent = "🎰 Крутить!";
        }

        resultEl.classList.remove("hidden");
        if (tg && tg.HapticFeedback) {
          try { tg.HapticFeedback.notificationOccurred("success"); } catch (_) {}
        }
      }, 6300);

    } catch (e) {
      setTimeout(() => {
        inner.style.transition = "transform 0.5s ease-out";
        inner.style.transform = `rotate(${startRot}deg)`;
        spinWheelRotation = startRot;
        $("spinError").textContent = "Ошибка соединения.";
        $("spinError").classList.remove("hidden");
        spinIsRunning = false;
        $("spinDoBtn").disabled = false;
      }, 1050);
    }
  });

  async function init() {
    const initData = (tg && tg.initData) || "";
    state.initData = initData;
    let payload;
    try {
      const resp = await fetch("/api/init", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ initData }),
      });
      payload = await resp.json();
    } catch (e) {
      console.error(e);
      $("userName").textContent = "Ошибка соединения";
      return;
    }

    const user = payload.user || {};
    renderUser(user);
    renderInviteLink(payload.invite_url || "");

    state.isAdmin = !!payload.is_admin;
    $("adminBtn").classList.toggle("hidden", !state.isAdmin);

    let alreadySeen = false;
    try {
      alreadySeen = localStorage.getItem(welcomeKey(user.id)) === "1";
    } catch (e) {}

    if (payload.is_new && !alreadySeen) {
      showWelcome(user.name);
    }

    fetchRate();
    setInterval(fetchRate, 60_000);
    loadCheckin();
    loadSpinStatus();

    if (window.location.hash === "#withdraw") openWithdraw();
    if (window.location.hash === "#tasks") setTab("tasks");
    if (window.location.hash === "#friends") setTab("friends");
    if (window.location.hash === "#admin" && state.isAdmin) openAdmin();
  }

  // ===== GAMES =====

  const PLAYER_COLORS = [
    "#e74c3c","#3498db","#2ecc71","#f39c12","#9b59b6",
    "#1abc9c","#e67e22","#e91e63","#00bcd4","#8bc34a",
    "#ff5722","#607d8b","#795548","#ffc107","#673ab7",
  ];

  const gameState = {
    room: null,
    gameId: null,
    pollTimer: null,
    countdownTimer: null,
    countdownEnd: null,
    bets: [],
    status: null,
    resultShown: false,
  };

  function stopGamePoll() {
    if (gameState.pollTimer) { clearInterval(gameState.pollTimer); gameState.pollTimer = null; }
    if (gameState.countdownTimer) { clearInterval(gameState.countdownTimer); gameState.countdownTimer = null; }
  }

  // Build SVG pie wheel from bets array
  function renderGameWheel(bets) {
    const svg = $("gameWheelSlices");
    const centerText = $("gameWheelCenterText");
    svg.innerHTML = "";
    const total = bets.reduce((s, b) => s + Number(b.amount), 0);
    if (!bets.length || total <= 0) {
      centerText.textContent = "ждём…";
      return;
    }
    centerText.textContent = fmtStars(total) + " ★";
    const cx = 110, cy = 110, r = 108, ri = 28;
    let startAngle = -Math.PI / 2;
    bets.forEach((bet, i) => {
      const frac = Number(bet.amount) / total;
      const angle = frac * 2 * Math.PI;
      const endAngle = startAngle + angle;
      const largeArc = angle > Math.PI ? 1 : 0;
      const x1 = cx + r * Math.cos(startAngle), y1 = cy + r * Math.sin(startAngle);
      const x2 = cx + r * Math.cos(endAngle),   y2 = cy + r * Math.sin(endAngle);
      const color = PLAYER_COLORS[i % PLAYER_COLORS.length];
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", `M${cx} ${cy} L${x1} ${y1} A${r} ${r} 0 ${largeArc} 1 ${x2} ${y2} Z`);
      path.setAttribute("fill", color);
      path.setAttribute("stroke", "#181b22");
      path.setAttribute("stroke-width", "1.5");
      svg.appendChild(path);

      // Label — only if sector is big enough
      if (frac > 0.07) {
        const midAngle = startAngle + angle / 2;
        const lr = (r + ri) / 2;
        const tx = cx + lr * Math.cos(midAngle);
        const ty = cy + lr * Math.sin(midAngle);
        const name = (bet.user_name || "?").slice(0, 8);
        const pct  = Math.round(frac * 100) + "%";
        const txt = document.createElementNS("http://www.w3.org/2000/svg", "text");
        txt.setAttribute("x", tx); txt.setAttribute("y", ty - 5);
        txt.setAttribute("text-anchor", "middle");
        txt.setAttribute("font-size", "9");
        txt.setAttribute("fill", "#fff");
        txt.setAttribute("font-weight", "700");
        txt.textContent = name;
        svg.appendChild(txt);
        const pctEl = document.createElementNS("http://www.w3.org/2000/svg", "text");
        pctEl.setAttribute("x", tx); pctEl.setAttribute("y", ty + 7);
        pctEl.setAttribute("text-anchor", "middle");
        pctEl.setAttribute("font-size", "9");
        pctEl.setAttribute("fill", "rgba(255,255,255,0.75)");
        pctEl.textContent = pct;
        svg.appendChild(pctEl);
      }
      startAngle = endAngle;
    });
  }

  function renderGameBets(bets) {
    const list = $("gameBetsList");
    const total = bets.reduce((s, b) => s + Number(b.amount), 0);
    if (!bets.length) {
      list.innerHTML = '<div class="game-bets-empty">Ещё никто не поставил</div>';
      return;
    }
    list.innerHTML = bets.map((b, i) => {
      const color = PLAYER_COLORS[i % PLAYER_COLORS.length];
      const pct = total > 0 ? Math.round((Number(b.amount) / total) * 100) : 0;
      return `<div class="game-bet-row-item">
        <div class="game-bet-row-item__swatch" style="background:${color}"></div>
        <div class="game-bet-row-item__name">${b.user_name || "?"}</div>
        <div class="game-bet-row-item__amount">${fmtStars(b.amount)} ★</div>
        <div class="game-bet-row-item__pct">${pct}%</div>
      </div>`;
    }).join("");
  }

  function updateGameCountdownUI() {
    if (!gameState.countdownEnd) return;
    const secLeft = Math.max(0, Math.ceil((new Date(gameState.countdownEnd + "Z") - Date.now()) / 1000));
    $("gameCountdownSecs").textContent = secLeft;
    if (secLeft <= 0) {
      clearInterval(gameState.countdownTimer);
      gameState.countdownTimer = null;
    }
  }

  function updateGameBalanceDisplay() {
    const bal = state.user ? Number(state.user.balance) : 0;
    $("gameBalanceDisplay").textContent = "Баланс: " + fmtStars(bal) + " ★";
  }

  function playRouletteStripAnimation(bets, winnerId, onComplete) {
    if (!bets || !bets.length) { onComplete(); return; }
    const TILE_W = 80;
    const TOTAL_TILES = 56;
    const WIN_IDX = TOTAL_TILES - 6;
    const total = bets.reduce((s, b) => s + Number(b.amount), 0);

    const pool = [];
    bets.forEach((b, i) => {
      const n = Math.max(1, Math.round((Number(b.amount) / total) * 20));
      for (let j = 0; j < n; j++) pool.push({ ...b, _ci: i });
    });

    const tiles = [];
    for (let i = 0; i < TOTAL_TILES; i++) {
      tiles.push(pool[Math.floor(Math.random() * pool.length)]);
    }
    const winnerBet = bets.find(b => b.user_id === winnerId) || bets[0];
    const winnerColorIdx = bets.indexOf(winnerBet);
    tiles[WIN_IDX] = { ...winnerBet, _ci: winnerColorIdx };

    const strip = $("rouletteStripInner");
    strip.innerHTML = tiles.map(t => {
      const color = PLAYER_COLORS[t._ci % PLAYER_COLORS.length];
      return `<div class="roulette-strip__tile" style="background:${color}">
        <span class="roulette-strip__name">${(t.user_name || "?").slice(0, 9)}</span>
        <span class="roulette-strip__amt">${fmtStars(t.amount)}★</span>
      </div>`;
    }).join("");

    const wrap = $("rouletteStripWrap");
    wrap.classList.remove("hidden");

    strip.style.transition = "none";
    strip.style.transform = "translateX(0px)";

    const viewport = $("rouletteStripViewport");
    const viewW = viewport.offsetWidth || 320;
    const targetX = -(WIN_IDX * TILE_W + TILE_W / 2 - viewW / 2);

    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        strip.style.transition = "transform 4s cubic-bezier(0.17, 0.67, 0.12, 1.0)";
        strip.style.transform = `translateX(${targetX}px)`;
      });
    });

    setTimeout(() => onComplete(), 4300);
  }

  function showGameResult(data) {
    const uid = state.user && state.user.id;
    const wname = data.winner_name || "?";
    const payout = fmtStars(Number(data.winner_payout) || 0);
    $("gameResultTitle").textContent = "Победитель: " + wname;
    $("gameResultPayout").textContent = "Выигрыш: " + payout + " ★ (−5% комиссия)";
    const isMe = uid && data.winner_id === uid;
    $("gameResultYou").classList.toggle("hidden", !isMe);
    $("gameResult").classList.remove("hidden");
    if (isMe && uid) {
      fetch("/api/me/" + uid).then(r => r.json()).then(u => {
        if (u && u.id) { renderUser(u); updateGameBalanceDisplay(); }
      }).catch(() => {});
    }
  }

  function applyGameData(data) {
    if (!data) return;
    gameState.status = data.status;
    gameState.bets   = data.bets || [];

    const pot = Number(data.total_pot) || 0;
    $("gamePotBadge").textContent = "Банк: " + fmtStars(pot) + " ★";

    const isCounting = data.status === "countdown";
    const isDone     = data.status === "done";

    $("gameCountdownBar").classList.toggle("hidden", !isCounting);
    $("gameWaitingNote").classList.toggle("hidden", isCounting || isDone);
    $("gameBetForm").classList.toggle("hidden", isDone);
    if (!isDone) $("gameResult").classList.add("hidden");

    updateGameBalanceDisplay();

    if (isCounting && data.countdown_end) {
      gameState.countdownEnd = data.countdown_end;
      updateGameCountdownUI();
      if (!gameState.countdownTimer) {
        gameState.countdownTimer = setInterval(updateGameCountdownUI, 500);
      }
    } else if (!isCounting) {
      if (gameState.countdownTimer) { clearInterval(gameState.countdownTimer); gameState.countdownTimer = null; }
      gameState.countdownEnd = null;
    }

    const uid = state.user && state.user.id;
    if (uid && gameState.room && !isDone) {
      const cfg = { 1: { max_bet: 1.0 }, 2: { max_bet: 30.0 }, 3: { max_bet: null } };
      const maxBet = cfg[gameState.room] ? cfg[gameState.room].max_bet : null;
      const myBet  = gameState.bets.find(b => b.user_id === uid);
      const myAmt  = myBet ? Number(myBet.amount) : 0;
      let hint = "";
      if (maxBet !== null) {
        const remaining = Math.max(0, maxBet - myAmt);
        hint = myAmt > 0
          ? `Ваша ставка: ${fmtStars(myAmt)} ★. Можно ещё: ${fmtStars(remaining)} ★`
          : `Лимит игрока: до ${fmtStars(maxBet)} ★`;
      } else {
        hint = myAmt > 0 ? `Ваша ставка: ${fmtStars(myAmt)} ★` : "Без лимита";
      }
      $("gameBetHint").textContent = hint;
    }

    renderGameWheel(gameState.bets);
    renderGameBets(gameState.bets);

    if (isDone && !gameState.resultShown) {
      gameState.resultShown = true;
      stopGamePoll();
      playRouletteStripAnimation(gameState.bets, data.winner_id, () => showGameResult(data));
    }
  }

  async function pollGame() {
    if (!gameState.gameId) return;
    try {
      const r = await fetch("/api/roulette/game/" + gameState.gameId);
      if (!r.ok) return;
      const data = await r.json();
      applyGameData(data);
    } catch (e) { /* ignore */ }
  }

  function openRouletteGame(data) {
    stopGamePoll();
    gameState.gameId = data.id;
    gameState.room   = data.room;
    gameState.status = data.status;
    gameState.resultShown = false;

    $("gameTitle").textContent = "🎡 Рулетка — Комната " + data.room;
    $("gameError").classList.add("hidden");
    $("gameError").textContent = "";
    $("gameResult").classList.add("hidden");
    $("rouletteStripWrap").classList.add("hidden");

    const cfg = { 1: { min: 0.01, max: 1 }, 2: { min: 0.01, max: 30 }, 3: { min: 0.01, max: null } };
    const c = cfg[data.room] || cfg[3];
    $("gameBetAmount").min = c.min;
    $("gameBetAmount").value = "";
    $("gameBetAmount").step = "0.01";
    $("gameBetAmount").placeholder = c.max ? `0.01 – ${c.max}` : "от 0.01";

    updateGameBalanceDisplay();
    applyGameData(data);
    $("rouletteGameModal").classList.remove("hidden");

    gameState.pollTimer = setInterval(pollGame, 2000);
  }

  async function joinRoom(room) {
    const uid = state.user && state.user.id;
    if (!uid) return;
    try {
      const r = await fetch("/api/roulette/join", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ room, user_id: uid }),
      });
      const data = await r.json();
      if (data && data.id) {
        $("rouletteRoomsModal").classList.add("hidden");
        openRouletteGame(data);
      }
    } catch (e) {
      console.error("joinRoom error", e);
    }
  }

  async function openRoulette() {
    // Load room statuses
    try {
      const r = await fetch("/api/roulette/rooms");
      const data = await r.json();
      const rooms = data.rooms || {};
      [1, 2, 3].forEach(n => {
        const el = $("roomStatus" + n);
        const room = rooms[n];
        if (room && room.id) {
          const players = room.players || 0;
          const pot = fmtStars(Number(room.total_pot) || 0);
          const stMap = { waiting: "⏳ Ожидание", countdown: "🔥 Игра идёт" };
          el.textContent = `${stMap[room.status] || "…"} · ${players} игр. · ${pot} ★`;
        } else {
          el.textContent = "Нет активной игры";
        }
      });
    } catch (e) {}
    $("rouletteRoomsModal").classList.remove("hidden");
  }

  // Bet button
  $("gameBetBtn").addEventListener("click", async () => {
    const uid = state.user && state.user.id;
    if (!uid || !gameState.gameId) return;
    const amount = parseFloat($("gameBetAmount").value);
    if (!amount || amount <= 0) {
      $("gameError").textContent = "Введите сумму ставки.";
      $("gameError").classList.remove("hidden");
      return;
    }
    $("gameError").classList.add("hidden");
    $("gameBetBtn").disabled = true;
    $("gameBetBtn").textContent = "…";
    try {
      const r = await fetch("/api/roulette/bet", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          game_id: gameState.gameId,
          user_id: uid,
          amount,
          room: gameState.room,
        }),
      });
      const res = await r.json();
      if (res.ok) {
        $("gameBetAmount").value = "";
        applyGameData(res.game);
        // update local bets from server response
        if (res.bets) { gameState.bets = res.bets; renderGameWheel(res.bets); renderGameBets(res.bets); }
        // update balance in state
        if (res.new_balance !== undefined) {
          state.user.balance = res.new_balance;
          renderBalance();
        }
      } else {
        $("gameError").textContent = res.message || "Ошибка ставки.";
        $("gameError").classList.remove("hidden");
      }
    } catch (e) {
      $("gameError").textContent = "Ошибка соединения.";
      $("gameError").classList.remove("hidden");
    }
    $("gameBetBtn").disabled = false;
    $("gameBetBtn").textContent = "Поставить";
  });

  // Play again
  $("gamePlayAgainBtn").addEventListener("click", () => {
    $("rouletteGameModal").classList.add("hidden");
    $("rouletteStripWrap").classList.add("hidden");
    gameState.resultShown = false;
    stopGamePoll();
    openRoulette();
  });

  // Room picker
  document.querySelectorAll(".room-card").forEach(card => {
    card.addEventListener("click", () => {
      const room = parseInt(card.dataset.room);
      joinRoom(room);
    });
  });

  // Open roulette from games view
  $("gameRouletteCard").addEventListener("click", () => openRoulette());

  // Close modals
  $("rouletteRoomsClose").addEventListener("click", () => {
    $("rouletteRoomsModal").classList.add("hidden");
  });
  $("rouletteGameClose").addEventListener("click", () => {
    $("rouletteGameModal").classList.add("hidden");
    stopGamePoll();
  });
  document.querySelectorAll("[data-close='rouletteRooms']").forEach(el =>
    el.addEventListener("click", () => $("rouletteRoomsModal").classList.add("hidden"))
  );
  document.querySelectorAll("[data-close='rouletteGame']").forEach(el =>
    el.addEventListener("click", () => { $("rouletteGameModal").classList.add("hidden"); stopGamePoll(); })
  );

  // ===== Admin games stats =====

  function _statsCard(num, label) {
    return `<div class="roulette-stat-card"><div class="roulette-stat-card__num">${num}</div><div class="roulette-stat-card__label">${label}</div></div>`;
  }
  function _todayBox(html) {
    return `<div class="game-stats-today-box"><div class="game-stats-today-title">📅 Сегодня</div>${html}</div>`;
  }

  async function loadAdminSpinStats() {
    const totalsEl = $("adminSpinTotals");
    const todayEl  = $("adminSpinToday");
    const tbody    = $("adminSpinBody");
    totalsEl.innerHTML = '<div class="admin__empty">Загрузка…</div>';
    try {
      const r = await fetch("/api/admin/games/spin/stats", { headers: { "X-Init-Data": state.initData } });
      if (!r.ok) throw new Error(r.status);
      const data = await r.json();
      const t = data.totals || {};
      totalsEl.innerHTML =
        _statsCard(t.total_spins || 0, "Всего вращений") +
        _statsCard((t.free_spins || 0), "Бесплатных") +
        _statsCard((t.paid_spins || 0), "Платных") +
        _statsCard(fmtStars(t.revenue || 0) + " ★", "Собрано") +
        _statsCard(fmtStars(t.profit || 0) + " ★", "Прибыль");
      const td = data.today || {};
      todayEl.innerHTML = td.total_spins > 0 ? _todayBox(
        _statsCard(td.total_spins || 0, "Вращений") +
        _statsCard(fmtStars(td.revenue || 0) + " ★", "Собрано") +
        _statsCard(fmtStars(td.profit || 0) + " ★", "Прибыль")
      ) : "";
      const days = data.days || [];
      if (!days.length) { tbody.innerHTML = '<tr><td colspan="7" class="admin__empty">Нет данных</td></tr>'; return; }
      tbody.innerHTML = days.map(d => `<tr>
        <td>${d.day}</td><td>${d.total_spins}</td><td>${d.free_spins}</td>
        <td>${d.paid_spins}</td><td>${fmtStars(d.revenue)} ★</td>
        <td>${fmtStars(d.paid_payout)} ★</td><td>${fmtStars(d.profit)} ★</td>
      </tr>`).join("");
    } catch (e) {
      totalsEl.innerHTML = '<div class="admin__empty">Ошибка загрузки</div>';
    }
  }

  async function loadAdminRouletteStats() {
    const totalsEl = $("adminRouletteTotals2");
    const todayEl  = $("adminRouletteToday");
    const tbody    = $("adminRouletteBody2");
    totalsEl.innerHTML = '<div class="admin__empty">Загрузка…</div>';
    try {
      const r = await fetch("/api/admin/roulette/stats", { headers: { "X-Init-Data": state.initData } });
      if (!r.ok) throw new Error(r.status);
      const data = await r.json();
      const t = data.totals || {};
      totalsEl.innerHTML =
        _statsCard(t.total_games || 0, "Всего игр") +
        _statsCard(fmtStars(t.total_pot_all || 0) + " ★", "Сумма ставок") +
        _statsCard(fmtStars(t.total_commission || 0) + " ★", "Комиссия (нам)");
      const td = data.today || {};
      todayEl.innerHTML = td.games_count > 0 ? _todayBox(
        _statsCard(td.games_count || 0, "Игр") +
        _statsCard(fmtStars(td.total_pot || 0) + " ★", "Ставки") +
        _statsCard(fmtStars(td.commission_earned || 0) + " ★", "Комиссия")
      ) : "";
      const days = data.days || [];
      if (!days.length) { tbody.innerHTML = '<tr><td colspan="4" class="admin__empty">Нет данных</td></tr>'; return; }
      tbody.innerHTML = days.map(d => `<tr>
        <td>${d.day}</td><td>${d.games_count}</td>
        <td>${fmtStars(d.total_pot)} ★</td><td>${fmtStars(d.commission_earned)} ★</td>
      </tr>`).join("");
    } catch (e) {
      totalsEl.innerHTML = '<div class="admin__empty">Ошибка загрузки</div>';
    }
  }

  async function loadAdminCrashStats() {
    const totalsEl = $("adminCrashTotals");
    const todayEl  = $("adminCrashToday");
    const tbody    = $("adminCrashBody");
    totalsEl.innerHTML = '<div class="admin__empty">Загрузка…</div>';
    try {
      const r = await fetch("/api/admin/games/crash/stats", { headers: { "X-Init-Data": state.initData } });
      if (!r.ok) throw new Error(r.status);
      const data = await r.json();
      const t = data.totals || {};
      totalsEl.innerHTML =
        _statsCard(t.total_games || 0, "Всего игр") +
        _statsCard(fmtStars(t.total_bets || 0) + " ★", "Сумма ставок") +
        _statsCard(fmtStars(t.total_payout || 0) + " ★", "Выплачено") +
        _statsCard(fmtStars(t.house_profit || 0) + " ★", "Наша прибыль");
      const td = data.today || {};
      todayEl.innerHTML = td.total_games > 0 ? _todayBox(
        _statsCard(td.total_games || 0, "Игр") +
        _statsCard(fmtStars(td.total_bets || 0) + " ★", "Ставки") +
        _statsCard(fmtStars(td.house_profit || 0) + " ★", "Прибыль")
      ) : "";
      const days = data.days || [];
      if (!days.length) { tbody.innerHTML = '<tr><td colspan="5" class="admin__empty">Нет данных</td></tr>'; return; }
      tbody.innerHTML = days.map(d => `<tr>
        <td>${d.day}</td><td>${d.games_count}</td>
        <td>${fmtStars(d.total_bets)} ★</td><td>${fmtStars(d.total_payout)} ★</td>
        <td>${fmtStars(d.house_profit)} ★</td>
      </tr>`).join("");
    } catch (e) {
      totalsEl.innerHTML = '<div class="admin__empty">Ошибка загрузки</div>';
    }
  }

  async function loadAdminPlinkoStats() {
    const totalsEl = $("adminPlinkoTotals");
    const todayEl  = $("adminPlinkoToday");
    const tbody    = $("adminPlinkoBody");
    totalsEl.innerHTML = '<div class="admin__empty">Загрузка…</div>';
    if (todayEl) todayEl.innerHTML = "";
    try {
      const r = await fetch("/api/admin/games/plinko/stats", { headers: { "X-Init-Data": state.initData } });
      if (!r.ok) throw new Error(r.status);
      const data = await r.json();
      const t = data.totals || {};
      totalsEl.innerHTML =
        _statsCard(t.games || 0, "Всего игр") +
        _statsCard(fmtStars(t.total_bet || 0) + " ★", "Сумма ставок") +
        _statsCard(fmtStars(t.total_payout || 0) + " ★", "Выплачено") +
        _statsCard(fmtStars(t.profit || 0) + " ★", "Наша прибыль");
      const td = data.today || {};
      if (todayEl) {
        todayEl.innerHTML = (td.games || 0) > 0 ? _todayBox(
          _statsCard(td.games || 0, "Игр") +
          _statsCard(fmtStars(td.total_bet || 0) + " ★", "Ставки") +
          _statsCard(fmtStars(td.total_payout || 0) + " ★", "Выплата") +
          _statsCard(fmtStars(td.profit || 0) + " ★", "Прибыль")
        ) : "";
      }
      const days = data.days || data.by_day || [];
      if (!days.length) { tbody.innerHTML = '<tr><td colspan="5" class="admin__empty">Нет данных</td></tr>'; return; }
      tbody.innerHTML = days.map(d => `<tr>
        <td>${d.day}</td><td>${d.games}</td>
        <td>${fmtStars(d.total_bet)} ★</td><td>${fmtStars(d.total_payout)} ★</td>
        <td>${fmtStars(d.profit)} ★</td>
      </tr>`).join("");
    } catch (e) {
      totalsEl.innerHTML = '<div class="admin__empty">Ошибка загрузки</div>';
    }
  }

  // ===== CRASH GAME =====

  // Must match CRASH_SPEED in db.py
  const CRASH_SPEED_JS = 0.06;
  // Multiplier displayed the moment the round starts
  const CRASH_START_MULT = 1.01;
  // Display lag, in ms. The shown multiplier trails reality by this much so
  // the server-side "crashed" status almost always arrives BEFORE the client
  // would have animated past the real crash multiplier — eliminating the
  // post-crash number jump.
  const CRASH_DISPLAY_LAG_MS = 600;

  const crashState = {
    gameId: null,
    status: null,
    bettingEndsAt: null,
    startedAt: null,
    startedAtMs: null,
    myBet: null,
    pollTimer: null,
    animRaf: null,
    countdownTimer: null,
    crashAnimRaf: null,
    lastShownMult: 1.0,
    lastDisplayedText: "",
    resultShown: false,
  };

  function stopCrashTimers() {
    if (crashState.pollTimer)     { clearInterval(crashState.pollTimer);     crashState.pollTimer = null; }
    if (crashState.animRaf)       { cancelAnimationFrame(crashState.animRaf); crashState.animRaf = null; }
    if (crashState.countdownTimer){ clearInterval(crashState.countdownTimer); crashState.countdownTimer = null; }
    if (crashState.crashAnimRaf)  { cancelAnimationFrame(crashState.crashAnimRaf); crashState.crashAnimRaf = null; }
  }

  function currentCrashMult() {
    if (!crashState.startedAtMs) return CRASH_START_MULT;
    const elapsedMs = Date.now() - crashState.startedAtMs - CRASH_DISPLAY_LAG_MS;
    const elapsed = Math.max(0, elapsedMs / 1000);
    // Floor at 1.01 so the round visibly starts at x1.01, never at 1.00
    return Math.max(CRASH_START_MULT, Math.exp(CRASH_SPEED_JS * elapsed));
  }

  // Tilt and float the rocket as the multiplier climbs.
  // CSS transition smooths the value between updates, so we can update with
  // a small delta without jitter.
  function updateRocketTransform(m) {
    const rocket = $("crashRocket");
    if (!rocket) return;
    const lift = Math.min(160, Math.log(Math.max(1, m)) * 60);
    const tilt = Math.min(18, (m - 1) * 6);
    rocket.style.transform = `translate3d(0, ${-lift}px, 0) rotate(${-tilt}deg)`;
  }

  // Render the multiplier text at most once per repaint, only if the value
  // has actually changed (avoids redundant DOM writes).
  function setCrashDisplay(m, md, cashEl) {
    const text = m.toFixed(2) + "×";
    if (text !== crashState.lastDisplayedText) {
      if (md) md.textContent = text;
      if (cashEl) cashEl.textContent = m.toFixed(2);
      crashState.lastDisplayedText = text;
    }
    updateRocketTransform(m);
  }

  function startCrashAnim() {
    if (crashState.animRaf) return;
    const md = $("crashMultDisplay");
    const cashEl = $("crashCashoutMult");
    const tick = () => {
      if (crashState.status !== "running") {
        crashState.animRaf = null;
        return;
      }
      const m = currentCrashMult();
      crashState.lastShownMult = m;
      setCrashDisplay(m, md, cashEl);
      crashState.animRaf = requestAnimationFrame(tick);
    };
    crashState.animRaf = requestAnimationFrame(tick);
  }

  // Move the displayed multiplier to the real crash value.
  // - If the display is already at/past the target, snap immediately.
  // - Otherwise tween up to it over ~300ms via requestAnimationFrame.
  function animateToCrashMult(target) {
    if (crashState.crashAnimRaf) { cancelAnimationFrame(crashState.crashAnimRaf); crashState.crashAnimRaf = null; }
    const md = $("crashMultDisplay");
    if (!md) return;
    const start = Math.max(CRASH_START_MULT, crashState.lastShownMult || CRASH_START_MULT);
    if (start >= target - 0.005) {
      setCrashDisplay(target, md, null);
      crashState.lastShownMult = target;
      return;
    }
    const t0 = performance.now();
    const dur = 300;
    const step = (now) => {
      const t = Math.min(1, (now - t0) / dur);
      const e = 1 - Math.pow(1 - t, 3);
      const v = start + (target - start) * e;
      setCrashDisplay(v, md, null);
      if (t < 1) {
        crashState.crashAnimRaf = requestAnimationFrame(step);
      } else {
        crashState.crashAnimRaf = null;
        setCrashDisplay(target, md, null);
        crashState.lastShownMult = target;
      }
    };
    crashState.crashAnimRaf = requestAnimationFrame(step);
  }

  function showCrashExplosion() {
    const ex = $("crashExplosion");
    const rocket = $("crashRocket");
    if (rocket) rocket.classList.add("crash-rocket--exploded");
    if (!ex) return;
    ex.classList.remove("hidden");
    // restart animation
    ex.style.animation = "none";
    // force reflow
    void ex.offsetWidth;
    ex.style.animation = "";
  }

  function resetCrashRocket() {
    const rocket = $("crashRocket");
    if (rocket) {
      rocket.classList.remove("crash-rocket--exploded");
      rocket.style.transform = "";
    }
    const ex = $("crashExplosion");
    if (ex) ex.classList.add("hidden");
  }

  function renderCrashPlayers(bets) {
    const el = $("crashPlayersList");
    if (!bets || !bets.length) { el.innerHTML = '<div class="crash-empty">Ставок нет</div>'; return; }
    el.innerHTML = bets.map(b => {
      let badge = "";
      if (b.status === "won")  badge = `<span class="crash-badge crash-badge--won">×${Number(b.cashout_multiplier).toFixed(2)}</span>`;
      if (b.status === "lost") badge = `<span class="crash-badge crash-badge--lost">💥 проигрыш</span>`;
      return `<div class="crash-player-row">
        <span class="crash-player-name">${b.user_name || "?"}</span>
        <span class="crash-player-bet">${fmtStars(b.amount)} ★</span>
        ${badge}
        ${b.payout > 0 ? `<span class="crash-player-payout">+${fmtStars(b.payout)} ★</span>` : ""}
      </div>`;
    }).join("");
  }

  function applyCrashData(data) {
    if (!data) return;
    const prevStatus = crashState.status;
    crashState.gameId       = data.id;
    crashState.status       = data.status;
    crashState.bettingEndsAt = data.betting_ends_at;
    crashState.startedAt    = data.started_at;
    crashState.startedAtMs  = data.started_at
      ? new Date(data.started_at + "Z").getTime()
      : null;
    crashState.myBet        = data.my_bet;

    const isBetting = data.status === "betting";
    const isRunning = data.status === "running";
    const isCrashed = data.status === "crashed";

    // Multiplier display
    const md = $("crashMultDisplay");
    if (isCrashed) {
      const cm = Number(data.crash_multiplier) || CRASH_START_MULT;
      md.className = "crash-mult-display crash-mult-crashed";
      $("crashStatusText").textContent = "💥 CRASH!";
      // Stop the running animation but tween smoothly from where we were
      // showing to the actual crash value, then play the explosion.
      if (crashState.animRaf) { cancelAnimationFrame(crashState.animRaf); crashState.animRaf = null; }
      animateToCrashMult(cm);
      showCrashExplosion();
      // Stop polling/countdown but keep the crash tween running
      if (crashState.pollTimer)     { clearInterval(crashState.pollTimer);     crashState.pollTimer = null; }
      if (crashState.countdownTimer){ clearInterval(crashState.countdownTimer); crashState.countdownTimer = null; }
      if (!crashState.resultShown) {
        crashState.resultShown = true;
        // Refresh user balance if we had an active bet that is now lost
        if (data.my_bet && data.my_bet.status === "lost" && state.user) {
          fetch("/api/me/" + state.user.id).then(r => r.json()).then(u => { if (u && u.id) renderUser(u); }).catch(() => {});
        }
        setTimeout(loadCrashGame, 5500);
      }
    } else if (isRunning) {
      md.className = "crash-mult-display crash-mult-running";
      $("crashStatusText").textContent = "🚀 Игра идёт!";
      resetCrashRocket();
      // Show 1.01 immediately, never the flat 1.00×
      md.textContent = CRASH_START_MULT.toFixed(2) + "×";
      crashState.lastShownMult = CRASH_START_MULT;
      crashState.lastDisplayedText = "";
      startCrashAnim();
    } else {
      md.textContent = "1.00×";
      md.className = "crash-mult-display";
      $("crashStatusText").textContent = "⏳ Ставки принимаются…";
      if (crashState.animRaf) { cancelAnimationFrame(crashState.animRaf); crashState.animRaf = null; }
      resetCrashRocket();
      crashState.lastShownMult = 1.0;
      crashState.lastDisplayedText = "";
    }

    // Countdown
    if (isBetting && data.betting_ends_at) {
      $("crashCountdownWrap").classList.remove("hidden");
      const tick = () => {
        const s = Math.max(0, Math.ceil((new Date(data.betting_ends_at + "Z") - Date.now()) / 1000));
        $("crashCountdownSecs").textContent = s;
      };
      tick();
      if (!crashState.countdownTimer) crashState.countdownTimer = setInterval(tick, 500);
    } else {
      $("crashCountdownWrap").classList.add("hidden");
      if (crashState.countdownTimer) { clearInterval(crashState.countdownTimer); crashState.countdownTimer = null; }
    }

    // Bet form / cashout visibility
    const hasActiveBet = data.my_bet && data.my_bet.status === "active";
    const alreadyBet   = !!data.my_bet;
    $("crashBetForm").classList.toggle("hidden",     isCrashed || isRunning || (isBetting && alreadyBet));
    $("crashAlreadyBet").classList.toggle("hidden",  !(isBetting && alreadyBet));
    $("crashCashoutWrap").classList.toggle("hidden", !isRunning || !hasActiveBet);

    if (data.my_bet && data.my_bet.amount) {
      $("crashMyBetInfo").textContent = "Ваша ставка: " + fmtStars(data.my_bet.amount) + " ★";
    }

    $("crashBalanceDisplay").textContent = "Баланс: " + fmtStars(state.user ? state.user.balance : 0) + " ★";
    renderCrashPlayers(data.bets || []);
  }

  async function loadCrashGame() {
    crashState.resultShown = false;
    $("crashError").classList.add("hidden");
    try {
      const uid = state.user ? state.user.id : "";
      const r = await fetch("/api/crash/current?user_id=" + uid);
      if (!r.ok) throw new Error(r.status);
      const data = await r.json();
      applyCrashData(data);
      if (!crashState.pollTimer) {
        crashState.pollTimer = setInterval(async () => {
          try {
            const uid2 = state.user ? state.user.id : "";
            const gid  = crashState.gameId || "";
            const r2 = await fetch(`/api/crash/current?user_id=${uid2}&game_id=${gid}`);
            if (!r2.ok) return;
            applyCrashData(await r2.json());
          } catch (_) {}
        }, 350);
      }
    } catch(e) {
      $("crashError").textContent = "Ошибка загрузки игры.";
      $("crashError").classList.remove("hidden");
    }
  }

  function openCrashGame() {
    $("crashModal").classList.remove("hidden");
    stopCrashTimers();
    loadCrashGame();
  }

  function closeCrashGame() {
    $("crashModal").classList.add("hidden");
    stopCrashTimers();
  }

  // Crash card click
  $("gameCrashCard").addEventListener("click", () => {
    if (!state.user || !state.user.id) return;
    openCrashGame();
  });
  $("crashClose").addEventListener("click", closeCrashGame);

  // Place crash bet
  $("crashBetBtn").addEventListener("click", async () => {
    const uid = state.user && state.user.id;
    if (!uid || !crashState.gameId) return;
    const amount = parseFloat($("crashBetAmount").value);
    if (!amount || amount < 0.05) {
      $("crashError").textContent = "Минимальная ставка 0.05 ★";
      $("crashError").classList.remove("hidden");
      return;
    }
    $("crashError").classList.add("hidden");
    $("crashBetBtn").disabled = true;
    try {
      const r = await fetch("/api/crash/bet", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ game_id: crashState.gameId, user_id: uid, amount }),
      });
      const data = await r.json();
      if (!data.ok) {
        $("crashError").textContent = data.message || "Ошибка ставки.";
        $("crashError").classList.remove("hidden");
      } else {
        $("crashBetAmount").value = "";
        if (state.user && data.new_balance !== undefined) {
          state.user.balance = data.new_balance;
          renderUser(state.user);
        }
        // Refresh game state immediately
        const uid2 = state.user ? state.user.id : "";
        const r2 = await fetch(`/api/crash/current?user_id=${uid2}&game_id=${crashState.gameId}`);
        if (r2.ok) applyCrashData(await r2.json());
      }
    } catch(_) {
      $("crashError").textContent = "Ошибка соединения.";
      $("crashError").classList.remove("hidden");
    }
    $("crashBetBtn").disabled = false;
  });

  // Cash out
  $("crashCashoutBtn").addEventListener("click", async () => {
    const uid = state.user && state.user.id;
    // Capture the game id at click time — by the time the request returns
    // crashState.gameId may have advanced to the next round.
    const gid = crashState.gameId;
    if (!uid || !gid) return;
    $("crashCashoutBtn").disabled = true;
    $("crashError").classList.add("hidden");
    try {
      const r = await fetch("/api/crash/cashout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ game_id: gid, user_id: uid }),
      });
      const data = await r.json();
      if (!data.ok) {
        $("crashError").textContent = data.message || "Не удалось вывести.";
        $("crashError").classList.remove("hidden");
        $("crashCashoutBtn").disabled = false;
      } else {
        if (state.user && data.new_balance !== undefined) {
          state.user.balance = data.new_balance;
          renderUser(state.user);
        }
        $("crashCashoutWrap").classList.add("hidden");
        // Show toast
        const toast = document.createElement("div");
        toast.className = "crash-cashout-toast";
        toast.textContent = "✅ Выведено ×" + data.cashout_multiplier + " → +" + fmtStars(data.payout) + " ★";
        $("crashModal").querySelector(".crash-game-card").appendChild(toast);
        setTimeout(() => toast.remove(), 3000);
        // Refresh state
        const uid2 = state.user ? state.user.id : "";
        const r2 = await fetch(`/api/crash/current?user_id=${uid2}&game_id=${crashState.gameId}`);
        if (r2.ok) applyCrashData(await r2.json());
      }
    } catch(_) {
      $("crashError").textContent = "Ошибка соединения.";
      $("crashError").classList.remove("hidden");
      $("crashCashoutBtn").disabled = false;
    }
  });

  // ---------- Transactions (home tab) ----------
  function fmtTxAmount(amount, currency) {
    const sign = amount > 0 ? "+" : (amount < 0 ? "−" : "");
    const abs = Math.abs(amount);
    const num = currency === "stars"
      ? fmtStars(abs)
      : (currency === "ton"
          ? abs.toFixed(4)
          : Math.round(abs).toString());
    const suf = currency === "stars" ? " ★"
              : currency === "adstar" ? " ADSTAR"
              : currency === "ton"    ? " TON" : "";
    return `${sign}${num}${suf}`;
  }
  const TX_LABELS = {
    task_reward:        "Награда за задание",
    referral_bonus:     "Реферальный бонус",
    milestone_25:       "Бонус за 25 заданий",
    referral_milestone: "Бонус наставника",
    promo_redeem:       "Активация промокода",
    daily_checkin:      "Ежедневный вход",
    spin_paid_cost:     "Платное вращение",
    spin_prize:         "Приз вращения (платное)",
    spin_prize_free:    "Приз вращения (бесплатное)",
    roulette_bet:       "Ставка рулетка",
    roulette_win:       "Выигрыш рулетка",
    crash_bet:          "Ставка Crash",
    crash_cashout:      "Вывод Crash",
    contest_entry:      "Участие в конкурсе",
    contest_won:        "Выигрыш конкурс",
    withdraw_request:   "Заявка на вывод",
    withdraw_refund:    "Возврат — вывод отклонён",
    withdraw_approved:  "Вывод одобрен",
    plinko_bet:         "Plinko — ставка",
    plinko_win:         "Plinko — выигрыш",
    admin_adjust:       "Корректировка админом",
    ad_view_adsgram:    "Просмотр рекламы (AdsGram)",
    ad_view_taddy:      "Просмотр рекламы (Taddy)",
    ad_view_richads:    "Просмотр рекламы (RichAds)",
    reward_callback:    "Награда от рекламной сети",
  };
  function renderTransactions() {
    const wrap = $("txList");
    if (!wrap) return;
    if (!state.transactions || !state.transactions.length) {
      wrap.innerHTML = '<div class="tx-empty">Операций пока нет</div>';
      return;
    }
    wrap.innerHTML = "";
    for (const tx of state.transactions) {
      const row = document.createElement("div");
      const positive = tx.amount > 0;
      row.className = "tx-row " + (positive ? "tx-row--pos" : "tx-row--neg");
      const ts = tx.created_at ? new Date(tx.created_at * 1000) : null;
      const dateStr = ts
        ? ts.toLocaleDateString("ru-RU", { day: "2-digit", month: "short" }) +
          " " + ts.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })
        : "";
      row.innerHTML = `
        <div class="tx-row__main">
          <div class="tx-row__title"></div>
          <div class="tx-row__date"></div>
        </div>
        <div class="tx-row__amount"></div>
      `;
      row.querySelector(".tx-row__title").textContent =
        TX_LABELS[tx.kind] || tx.description || tx.kind;
      row.querySelector(".tx-row__date").textContent = dateStr;
      row.querySelector(".tx-row__amount").textContent =
        fmtTxAmount(tx.amount, tx.currency);
      wrap.appendChild(row);
    }
  }
  async function loadTransactions() {
    const wrap = $("txList");
    if (!wrap) return;
    if (!state.user || !state.user.id) {
      wrap.innerHTML = '<div class="tx-empty">Войдите, чтобы видеть историю</div>';
      return;
    }
    wrap.innerHTML = '<div class="tx-empty">Загрузка…</div>';
    try {
      const r = await fetch(`/api/me/${state.user.id}/transactions?limit=50`);
      if (!r.ok) throw new Error(r.status);
      const data = await r.json();
      state.transactions = data.transactions || [];
      renderTransactions();
    } catch (_) {
      wrap.innerHTML = '<div class="tx-empty">Не удалось загрузить историю</div>';
    }
  }
  const txRefreshBtn = $("txRefreshBtn");
  if (txRefreshBtn) txRefreshBtn.addEventListener("click", loadTransactions);

  // ---------- Admin: Withdrawals ----------
  function wdMethodLabel(m) {
    return m === "xrocket_ton" ? "xRocket TON" :
           m === "telegram_stars" ? "Telegram Stars" : (m || "—");
  }
  function wdStatusLabel(s) {
    return s === "pending"  ? "Ожидает"
         : s === "approved" ? "Одобрена"
         : s === "rejected" ? "Отклонена" : (s || "—");
  }
  function wdPayoutLine(w) {
    if (w.method === "xrocket_ton") {
      const ton = w.payout_ton != null ? Number(w.payout_ton).toFixed(4) : "—";
      return `${ton} TON`;
    }
    return `${fmtStars(w.amount_stars || 0)} ★`;
  }

  async function loadAdminWithdrawals(status) {
    state.admin.wdStatus = status || "pending";
    document.querySelectorAll('#admin-withdrawals [data-wd-status]').forEach(b =>
      b.classList.toggle("admin-sub-tab--active", b.dataset.wdStatus === state.admin.wdStatus)
    );
    const list = $("adminWithdrawalsList");
    list.innerHTML = '<div class="admin__empty">Загрузка…</div>';
    try {
      const data = await adminFetch(`/api/admin/withdrawals?status=${state.admin.wdStatus}`);
      state.admin.withdrawals = data.withdrawals || [];
      const pendingCount = (data.pending_count != null) ? data.pending_count :
        (state.admin.wdStatus === "pending" ? state.admin.withdrawals.length : null);
      if (pendingCount != null) updateWdBadge(pendingCount);
      renderAdminWithdrawals();
    } catch (e) {
      list.innerHTML = `<div class="admin__empty">Ошибка: ${e.message || "не удалось загрузить"}</div>`;
    }
  }
  function updateWdBadge(n) {
    const el = $("adminWdBadge");
    if (!el) return;
    if (n > 0) {
      el.textContent = String(n);
      el.classList.remove("hidden");
    } else {
      el.classList.add("hidden");
    }
  }
  function renderAdminWithdrawals() {
    const list = $("adminWithdrawalsList");
    list.innerHTML = "";
    if (!state.admin.withdrawals.length) {
      list.innerHTML = '<div class="admin__empty">Заявок нет</div>';
      return;
    }
    for (const w of state.admin.withdrawals) {
      const card = document.createElement("div");
      card.className = "admin-task wd-row wd-row--" + (w.status || "pending");
      const ts = w.created_at ? new Date(w.created_at * 1000) : null;
      const dateStr = ts ? ts.toLocaleString("ru-RU") : "";
      card.innerHTML = `
        <div class="wd-row__head">
          <div class="wd-row__user"></div>
          <div class="wd-row__amount">${fmtStars(w.amount_stars || 0)} ★</div>
        </div>
        <div class="wd-row__meta">
          <span></span>
          <span></span>
        </div>
        <div class="wd-row__date"></div>
      `;
      const uname = w.username ? "@" + w.username : (w.first_name || ("ID " + w.user_id));
      card.querySelector(".wd-row__user").textContent = uname + " · ID " + w.user_id;
      card.querySelectorAll(".wd-row__meta span")[0].textContent = wdMethodLabel(w.method);
      card.querySelectorAll(".wd-row__meta span")[1].textContent = "→ " + wdPayoutLine(w);
      card.querySelector(".wd-row__date").textContent =
        dateStr + " · " + wdStatusLabel(w.status);
      card.addEventListener("click", () => openWithdrawalModal(w));
      list.appendChild(card);
    }
  }
  // -------- Admin: Ads tab --------
  const AD_NET_LABELS_ADMIN = { adsgram: "AdsGram", taddy: "Taddy", richads: "RichAds" };
  const AD_NETS = ["adsgram", "taddy", "richads"];

  async function loadAdminAds() {
    $("adminAdsTotals").innerHTML = '<div class="admin__empty">Загрузка…</div>';
    $("adminAdsProviders").innerHTML = "";
    $("adminAdsTodayBody").innerHTML = '<tr><td colspan="4" class="admin__empty">Загрузка…</td></tr>';
    $("adminAdsDailyBody").innerHTML = '<tr><td colspan="5" class="admin__empty">Загрузка…</td></tr>';

    // Wire reset button (idempotent — remove old listener first by cloning).
    const resetBtn = $("adminAdsResetBtn");
    if (resetBtn) {
      const fresh = resetBtn.cloneNode(true);
      resetBtn.parentNode.replaceChild(fresh, resetBtn);
      fresh.addEventListener("click", async () => {
        if (!confirm("Удалить всю статистику просмотров рекламы? Балансы не затронуты.")) return;
        fresh.disabled = true;
        try {
          const res = await adminFetch("/api/admin/ads/reset", { method: "POST" });
          alert(`Удалено записей: ${res.deleted || 0}`);
          loadAdminAds();
        } catch (e) {
          alert("Ошибка: " + (e.message || "не удалось сбросить"));
          fresh.disabled = false;
        }
      });
    }

    try {
      const data = await adminFetch("/api/admin/ads/stats");
      renderAdminAds(data);
    } catch (e) {
      $("adminAdsTotals").innerHTML =
        `<div class="admin__empty">Ошибка: ${e.message || "не удалось загрузить"}</div>`;
    }
  }

  function statCard(num, label) {
    return `<div class="roulette-stat-card">
      <div class="roulette-stat-card__num">${num}</div>
      <div class="roulette-stat-card__label">${label}</div>
    </div>`;
  }

  function renderAdminAds(data) {
    const gt = data.grand_total || {};
    $("adminAdsTotals").innerHTML =
      statCard(gt.views || 0, "Всего просмотров") +
      statCard(fmtStars(gt.stars || 0) + " ★", "Выплачено звёзд") +
      statCard((gt.adstar || 0).toLocaleString("ru-RU"), "Выплачено ADSTAR");

    // Per-provider enable/disable toggles
    const provWrap = $("adminAdsProviders");
    provWrap.innerHTML = "";
    const enabledMap = data.enabled || {};
    const totals = data.totals || {};
    for (const net of AD_NETS) {
      const label = AD_NET_LABELS_ADMIN[net] || net;
      const en = enabledMap[net] !== false;
      const t = totals[net] || {};
      const row = document.createElement("div");
      row.style.cssText =
        "display:flex;align-items:center;justify-content:space-between;" +
        "background:var(--card-bg,#1e1e2e);border-radius:10px;padding:10px 14px;gap:8px;";
      row.innerHTML = `
        <div>
          <div style="font-weight:600">${label}</div>
          <div style="font-size:.75rem;opacity:.6;margin-top:2px">
            ${t.views || 0} просм. · ${fmtStars(t.stars || 0)} ★ · ${(t.adstar||0).toLocaleString("ru-RU")} ADSTAR
          </div>
        </div>
        <button class="btn btn--ghost ads-toggle-btn" data-net="${net}" data-enabled="${en ? "1" : "0"}"
          style="min-width:90px;flex-shrink:0">
          ${en ? "✓ Включён" : "✗ Выключен"}
        </button>
      `;
      const btn = row.querySelector(".ads-toggle-btn");
      btn.style.opacity = en ? "1" : "0.5";
      btn.addEventListener("click", async () => {
        const nowEnabled = btn.dataset.enabled === "1";
        const next = !nowEnabled;
        btn.disabled = true;
        try {
          await adminFetch(`/api/admin/ads/provider/${net}/toggle`, {
            method: "POST",
            body: JSON.stringify({ enabled: next }),
          });
          btn.dataset.enabled = next ? "1" : "0";
          btn.textContent = next ? "✓ Включён" : "✗ Выключен";
          btn.style.opacity = next ? "1" : "0.5";
        } catch (e) {
          alert("Ошибка: " + (e.message || "не удалось сохранить"));
        } finally {
          btn.disabled = false;
        }
      });
      provWrap.appendChild(row);
    }

    // Today table
    const todayBody = $("adminAdsTodayBody");
    const todayData = data.today || {};
    todayBody.innerHTML = "";
    let hasTodayData = false;
    for (const net of AD_NETS) {
      const t = todayData[net] || {};
      if (!t.views) continue;
      hasTodayData = true;
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${AD_NET_LABELS_ADMIN[net] || net}</td>
        <td>${t.views || 0}</td>
        <td>${fmtStars(t.stars || 0)}</td>
        <td>${(t.adstar || 0).toLocaleString("ru-RU")}</td>
      `;
      todayBody.appendChild(tr);
    }
    if (!hasTodayData) {
      todayBody.innerHTML = '<tr><td colspan="4" class="admin__empty">Сегодня просмотров нет</td></tr>';
    }

    // Daily history table
    const dailyBody = $("adminAdsDailyBody");
    dailyBody.innerHTML = "";
    const daily = data.daily || [];
    if (!daily.length) {
      dailyBody.innerHTML = '<tr><td colspan="5" class="admin__empty">Нет данных</td></tr>';
    } else {
      for (const row of daily) {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td>${row.date || ""}</td>
          <td>${AD_NET_LABELS_ADMIN[row.network] || row.network}</td>
          <td>${row.views || 0}</td>
          <td>${fmtStars(row.stars || 0)}</td>
          <td>${(row.adstar || 0).toLocaleString("ru-RU")}</td>
        `;
        dailyBody.appendChild(tr);
      }
    }
  }
  // -------- End admin ads --------

  function openWithdrawalModal(w) {
    state.admin.wdSelected = w;
    const uname = w.username ? "@" + w.username : (w.first_name || "");
    $("wdUser").textContent = (uname ? uname + " · " : "") + "ID " + w.user_id;
    $("wdMethod").textContent = wdMethodLabel(w.method);
    $("wdAmount").textContent = fmtStars(w.amount_stars || 0) + " ★";
    $("wdPayout").textContent = wdPayoutLine(w);
    $("wdAddress").textContent = w.address || "—";
    const ts = w.created_at ? new Date(w.created_at * 1000) : null;
    $("wdCreated").textContent = ts ? ts.toLocaleString("ru-RU") : "";
    $("wdStatus").textContent = wdStatusLabel(w.status);
    $("wdNote").value = w.admin_note || "";
    showError("wdError", "");
    const isPending = w.status === "pending";
    $("wdApproveBtn").classList.toggle("hidden", !isPending);
    $("wdRejectBtn").classList.toggle("hidden", !isPending);
    $("withdrawalModal").classList.remove("hidden");
  }
  function closeWithdrawalModal() {
    state.admin.wdSelected = null;
    $("withdrawalModal").classList.add("hidden");
  }
  async function decideWithdrawal(action) {
    const w = state.admin.wdSelected;
    if (!w) return;
    const note = $("wdNote").value.trim();
    const okBtn = $("wdApproveBtn");
    const rjBtn = $("wdRejectBtn");
    okBtn.disabled = true; rjBtn.disabled = true;
    showError("wdError", "");
    try {
      await adminFetch(`/api/admin/withdrawals/${w.id}`, {
        method: "POST",
        body: JSON.stringify({ action, note }),
      });
      closeWithdrawalModal();
      loadAdminWithdrawals(state.admin.wdStatus);
    } catch (e) {
      showError("wdError", e.message || "Не удалось обновить.");
    } finally {
      okBtn.disabled = false; rjBtn.disabled = false;
    }
  }
  document.querySelectorAll('#admin-withdrawals [data-wd-status]').forEach(btn => {
    btn.addEventListener("click", () => loadAdminWithdrawals(btn.dataset.wdStatus));
  });
  $("withdrawalClose").addEventListener("click", closeWithdrawalModal);
  document.querySelector("#withdrawalModal .modal__backdrop")
    .addEventListener("click", closeWithdrawalModal);
  $("wdApproveBtn").addEventListener("click", () => decideWithdrawal("approve"));
  $("wdRejectBtn").addEventListener("click", () => decideWithdrawal("reject"));

  // ---------- Admin: Contest detail (entries + pick winner) ----------
  function openContestDetail(contest) {
    state.admin.contestDetail = contest;
    $("contestDetailTitle").textContent = contest.title || contest.name || "Конкурс";
    $("contestDetailPrize").textContent = contest.prize || "—";
    $("contestDetailCount").textContent = String(contest.entries_count || 0);
    $("contestDetailEntries").innerHTML = '<div class="admin__empty">Загрузка…</div>';
    showError("contestDetailError", "");
    const winnerEl = $("contestDetailWinner");
    if (contest.winner_user_id) {
      const wname = contest.winner_username
        ? "@" + contest.winner_username
        : (contest.winner_first_name || ("ID " + contest.winner_user_id));
      winnerEl.textContent = wname;
      $("contestPickWinnerBtn").classList.add("hidden");
    } else {
      winnerEl.textContent = "не выбран";
      $("contestPickWinnerBtn").classList.remove("hidden");
    }
    $("contestDetailModal").classList.remove("hidden");
    loadContestEntries(contest.id);
  }
  function closeContestDetail() {
    state.admin.contestDetail = null;
    $("contestDetailModal").classList.add("hidden");
  }
  async function loadContestEntries(contestId) {
    const wrap = $("contestDetailEntries");
    try {
      const data = await adminFetch(`/api/admin/contests/${contestId}/entries`);
      const entries = data.entries || [];
      if (!entries.length) {
        wrap.innerHTML = '<div class="admin__empty">Нет участников</div>';
        return;
      }
      wrap.innerHTML = "";
      for (const e of entries) {
        const row = document.createElement("div");
        row.className = "contest-entry" + (e.is_winner ? " contest-entry--winner" : "");
        const uname = e.username ? "@" + e.username : (e.first_name || "");
        const ts = e.joined_at ? new Date(e.joined_at * 1000).toLocaleString("ru-RU") : "";
        row.innerHTML = `
          <div class="contest-entry__user"></div>
          <div class="contest-entry__date"></div>
        `;
        row.querySelector(".contest-entry__user").textContent =
          (e.is_winner ? "🏆 " : "") + (uname || ("ID " + e.user_id));
        row.querySelector(".contest-entry__date").textContent = ts;
        wrap.appendChild(row);
      }
    } catch (err) {
      wrap.innerHTML = `<div class="admin__empty">Ошибка: ${err.message || "не удалось загрузить"}</div>`;
    }
  }
  $("contestDetailClose").addEventListener("click", closeContestDetail);
  document.querySelector("#contestDetailModal .modal__backdrop")
    .addEventListener("click", closeContestDetail);
  $("contestPickWinnerBtn").addEventListener("click", async () => {
    const c = state.admin.contestDetail;
    if (!c) return;
    if (!window.confirm("Выбрать победителя случайно? Действие нельзя отменить.")) return;
    const btn = $("contestPickWinnerBtn");
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "Выбираем…";
    showError("contestDetailError", "");
    try {
      const data = await adminFetch(`/api/admin/contests/${c.id}/pick-winner`, {
        method: "POST",
        body: "{}",
      });
      const winner = data.winner || {};
      const wname = winner.username ? "@" + winner.username
        : (winner.first_name || ("ID " + winner.user_id));
      $("contestDetailWinner").textContent = wname;
      btn.classList.add("hidden");
      loadContestEntries(c.id);
      loadAdminContests();
    } catch (e) {
      showError("contestDetailError", e.message || "Не удалось выбрать победителя.");
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  });

  // Hook contest cards in admin list to open detail when clicked on the card body
  // (we wrap renderAdminContests by intercepting clicks on the entries count)
  document.addEventListener("click", (ev) => {
    const card = ev.target.closest(".admin-contest");
    if (!card) return;
    // Ignore clicks on action buttons (edit/toggle/delete)
    if (ev.target.closest(".admin-task__actions")) return;
    if (ev.target.closest("button")) return;
    const idx = Array.from(card.parentNode.children).indexOf(card);
    const c = state.admin.contests[idx];
    if (c) openContestDetail(c);
  });

  // ---------- Plinko ----------
  let PLINKO_CFG = null;
  async function ensurePlinkoConfig() {
    if (PLINKO_CFG) return PLINKO_CFG;
    const r = await fetch("/api/plinko/config");
    if (!r.ok) throw new Error("Не удалось загрузить конфигурацию Plinko");
    const cfg = await r.json();
    if (!cfg || !cfg.multipliers) throw new Error("Неверная конфигурация Plinko");
    PLINKO_CFG = cfg;
    return PLINKO_CFG;
  }
  // ---- Plinko board geometry helpers ----
  // Classic Galton board: row r has (r + 1) pegs, the ball enters each row at
  // a single column position equal to the cumulative number of "rights" so
  // far. After N rows the ball is in column [0..N], which maps 1:1 to N+1
  // bottom slots — meaning the visual landing slot always equals the slot
  // returned by the server.
  function _plinkoGeom(cfg, W, H) {
    const rows = cfg.rows;
    const slots = cfg.multipliers.length;       // rows + 1
    const top = 44;
    const bottom = 70;
    const sidePad = 14;                          // breathing room on edges
    const boardH = H - top - bottom;
    const rowGap = boardH / (rows + 1);
    const slotW = (W - sidePad * 2) / slots;
    const pegSpacing = slotW;                    // pegs sit on slot edges
    const ballR = Math.min(7, slotW * 0.32);
    const pegR = Math.max(3.2, slotW * 0.16);
    return {
      rows, slots, top, bottom, sidePad,
      boardH, rowGap, slotW, pegSpacing, ballR, pegR,
    };
  }

  // Position of the peg at (row, col). Row r has r+1 pegs at columns 0..r,
  // arranged as a centered isoceles triangle.
  function _pegPos(row, col, geom, W) {
    const cx = W / 2;
    const x = cx + (col - row / 2) * geom.pegSpacing;
    const y = geom.top + (row + 0.5) * geom.rowGap;
    return { x, y };
  }

  // Centre x of slot s along the bottom row.
  function _slotCenterX(s, geom, W) {
    const cx = W / 2;
    return cx + (s - geom.rows / 2) * geom.pegSpacing;
  }

  function _slotColors(m, highlight) {
    // Tiered color scheme (from cool to hot).
    if (highlight) return { top: "#ffe48a", bot: "#f5a623", glow: "rgba(255,205,60,0.55)" };
    if (m >= 5)      return { top: "#ff5d9b", bot: "#c2185b", glow: "rgba(255,93,155,0.35)" };
    if (m >= 2)      return { top: "#ffb84a", bot: "#e07a1f", glow: "rgba(255,184,74,0.30)" };
    if (m >= 1)      return { top: "#5fc8ff", bot: "#1f73c8", glow: "rgba(95,200,255,0.28)" };
    if (m >= 0.5)    return { top: "#7e85a3", bot: "#454a63", glow: "rgba(126,133,163,0.22)" };
    return            { top: "#5a6075", bot: "#2d3144", glow: "rgba(90,96,117,0.20)" };
  }

  function drawPlinkoBoard(ctx, cfg, ball, landedSlot) {
    const W = ctx.canvas.width, H = ctx.canvas.height;
    ctx.clearRect(0, 0, W, H);

    // Background — radial vignette over a deep navy gradient.
    const bg = ctx.createLinearGradient(0, 0, 0, H);
    bg.addColorStop(0, "#1c2440");
    bg.addColorStop(0.55, "#121633");
    bg.addColorStop(1, "#080a1a");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);

    // Soft top glow behind the drop point.
    const dropGlow = ctx.createRadialGradient(W / 2, 18, 2, W / 2, 18, 90);
    dropGlow.addColorStop(0, "rgba(255,205,60,0.30)");
    dropGlow.addColorStop(1, "rgba(255,205,60,0)");
    ctx.fillStyle = dropGlow;
    ctx.fillRect(0, 0, W, 120);

    const geom = _plinkoGeom(cfg, W, H);

    // Pegs — subtle drop shadow + radial highlight for a 3D feel.
    const pegR = geom.pegR;
    for (let row = 0; row < geom.rows; row++) {
      for (let col = 0; col <= row; col++) {
        const p = _pegPos(row, col, geom, W);
        // shadow
        ctx.beginPath();
        ctx.arc(p.x + 0.7, p.y + 1.2, pegR + 0.2, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(0,0,0,0.45)";
        ctx.fill();
        // highlighted disc
        const pg = ctx.createRadialGradient(p.x - 1, p.y - 1.2, 0.4, p.x, p.y, pegR);
        pg.addColorStop(0, "#ffffff");
        pg.addColorStop(0.55, "#e3eaf6");
        pg.addColorStop(1, "#7d8aa6");
        ctx.fillStyle = pg;
        ctx.beginPath();
        ctx.arc(p.x, p.y, pegR, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // Slot bins with gradient + glow when landed. Slots are centered under
    // the bottom column positions of the Galton triangle.
    const binTop = H - geom.bottom;
    for (let s = 0; s < geom.slots; s++) {
      const m = cfg.multipliers[s];
      const cx = _slotCenterX(s, geom, W);
      const isHit = (s === landedSlot);
      const c = _slotColors(m, isHit);
      const pad = 3;
      const rw = geom.slotW - pad * 2;
      const rx = cx - rw / 2;
      const ry = binTop + 4;
      const rh = geom.bottom - 8;
      // outer glow when hit
      if (isHit) {
        ctx.shadowColor = c.glow;
        ctx.shadowBlur = 18;
      } else {
        ctx.shadowBlur = 0;
      }
      const g = ctx.createLinearGradient(rx, ry, rx, ry + rh);
      g.addColorStop(0, c.top);
      g.addColorStop(1, c.bot);
      ctx.fillStyle = g;
      _roundRect(ctx, rx, ry, rw, rh, 8);
      ctx.fill();
      ctx.shadowBlur = 0;

      // Subtle inner highlight stripe at the top of the bin.
      ctx.fillStyle = "rgba(255,255,255,0.18)";
      _roundRect(ctx, rx, ry, rw, Math.min(8, rh / 3), 8);
      ctx.fill();

      // Label
      ctx.fillStyle = (m >= 1 || isHit) ? "#1a1208" : "#f5f7fa";
      ctx.font = "800 12px system-ui, -apple-system, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("×" + m, rx + rw / 2, ry + rh / 2);
    }

    // Side walls / chute hint
    ctx.strokeStyle = "rgba(255,255,255,0.06)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, geom.top - 4);
    ctx.lineTo(0, binTop);
    ctx.moveTo(W, geom.top - 4);
    ctx.lineTo(W, binTop);
    ctx.stroke();

    // Ball trail + ball
    if (ball) {
      const br = geom.ballR;
      if (ball.trail && ball.trail.length) {
        for (let i = 0; i < ball.trail.length; i++) {
          const t = ball.trail[i];
          const alpha = (i + 1) / ball.trail.length;
          ctx.globalAlpha = alpha * 0.55;
          const tg = ctx.createRadialGradient(t.x, t.y, 0.5, t.x, t.y, br);
          tg.addColorStop(0, "rgba(255,255,255,0.95)");
          tg.addColorStop(1, "rgba(255,205,60,0)");
          ctx.fillStyle = tg;
          ctx.beginPath();
          ctx.arc(t.x, t.y, br, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.globalAlpha = 1;
      }
      // Glow halo
      const halo = br * 2.2;
      const gl = ctx.createRadialGradient(ball.x, ball.y, 0.5, ball.x, ball.y, halo);
      gl.addColorStop(0, "rgba(255,235,150,0.55)");
      gl.addColorStop(1, "rgba(255,205,60,0)");
      ctx.fillStyle = gl;
      ctx.beginPath();
      ctx.arc(ball.x, ball.y, halo, 0, Math.PI * 2);
      ctx.fill();
      // Ball with shaded sphere look
      const bg2 = ctx.createRadialGradient(
        ball.x - br * 0.35, ball.y - br * 0.4, 0.4, ball.x, ball.y, br
      );
      bg2.addColorStop(0, "#ffffff");
      bg2.addColorStop(0.4, "#ffde7a");
      bg2.addColorStop(1, "#c98a00");
      ctx.fillStyle = bg2;
      ctx.beginPath();
      ctx.arc(ball.x, ball.y, br, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = "rgba(0,0,0,0.35)";
      ctx.lineWidth = 0.6;
      ctx.stroke();
    }
  }

  function _roundRect(ctx, x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + w - r, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r);
    ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    ctx.lineTo(x + r, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  }

  // Build an animation path from the deterministic L/R "path" returned by
  // the server. Each entry is 0 = bounce LEFT off the peg (column unchanged),
  // 1 = bounce RIGHT off the peg (column +1). After N rows the column equals
  // sum(path) which is exactly the slot index returned by the server.
  function _buildPlinkoWaypoints(cfg, path, landedSlot, geom, W, H) {
    const wps = [];
    const sideOff = geom.pegR + geom.ballR + 0.5; // half-spacing the ball clears
    const approachDy = geom.pegR + geom.ballR + 1.5;

    // Drop point: top-centre, just above row 0's single peg.
    const startPeg = _pegPos(0, 0, geom, W);
    wps.push({ x: startPeg.x, y: geom.top - 18 });

    let col = 0; // ball enters row r at column "col" (0..r), hits that peg.
    for (let r = 0; r < geom.rows; r++) {
      const dir =
        path && path[r] !== undefined ? (path[r] ? 1 : 0) : (Math.random() < 0.5 ? 0 : 1);
      const peg = _pegPos(r, col, geom, W);
      // 1) approach the peg from above
      wps.push({ x: peg.x, y: peg.y - approachDy, peg: true, approach: true });
      // 2) bounce point — to the chosen side, slightly below peg centre
      const bx = peg.x + (dir ? sideOff : -sideOff);
      const by = peg.y + geom.pegR * 0.6;
      wps.push({ x: bx, y: by, peg: true, bounce: true });
      // 3) update the Galton column. dir=1 → move right by one column
      if (dir) col += 1;
    }

    // Final descent into the slot. By construction `col === landedSlot` when
    // `path` is the sequence the server used to compute the slot. We still
    // honour `landedSlot` so the visual outcome matches the server outcome
    // even if the path is missing or partially mismatched.
    const targetCol = (landedSlot != null && landedSlot >= 0) ? landedSlot : col;
    const targetX = _slotCenterX(targetCol, geom, W);
    const finalY = H - geom.bottom + geom.ballR + 6;
    wps.push({ x: targetX, y: H - geom.bottom - 4 });
    wps.push({ x: targetX, y: finalY });
    return wps;
  }

  function animatePlinkoDrop(landedSlot, path) {
    return new Promise((resolve) => {
      const cfg = PLINKO_CFG;
      const canvas = $("plinkoCanvas");
      const ctx = canvas.getContext("2d");
      const W = canvas.width, H = canvas.height;
      const geom = _plinkoGeom(cfg, W, H);
      const wps = _buildPlinkoWaypoints(cfg, path || [], landedSlot, geom, W, H);

      // Per-segment durations: faster on straight descents, brief pauses on
      // bounces for a "tick" feel.
      const segs = [];
      for (let i = 0; i < wps.length - 1; i++) {
        const a = wps[i], b = wps[i + 1];
        const dy = Math.abs(b.y - a.y) + 1;
        let dur = 50 + dy * 4;
        if (b.bounce) dur = 120;
        segs.push({ a, b, dur });
      }
      const total = segs.reduce((s, x) => s + x.dur, 0);

      const start = performance.now();
      const trail = [];
      let lastBounce = -1;
      function frame(now) {
        const t = now - start;
        if (t >= total) {
          drawPlinkoBoard(ctx, cfg, { x: wps[wps.length - 1].x, y: wps[wps.length - 1].y, trail }, landedSlot);
          resolve();
          return;
        }
        // Find current segment.
        let acc = 0;
        let i = 0;
        for (; i < segs.length; i++) {
          if (t < acc + segs[i].dur) break;
          acc += segs[i].dur;
        }
        const seg = segs[Math.min(i, segs.length - 1)];
        const local = (t - acc) / seg.dur;
        // Ease-in for vertical drop, slight overshoot on bounce.
        const ease = seg.b.bounce
          ? local
          : (local * local * (3 - 2 * local)); // smoothstep
        const x = seg.a.x + (seg.b.x - seg.a.x) * ease;
        // Add a small parabolic arc on bounce segments.
        let y = seg.a.y + (seg.b.y - seg.a.y) * ease;
        if (seg.b.bounce) {
          y -= 6 * Math.sin(local * Math.PI);
        }
        trail.push({ x, y });
        if (trail.length > 14) trail.shift();
        drawPlinkoBoard(ctx, cfg, { x, y, trail }, -1);

        // Subtle haptic on bounce transitions.
        if (seg.b.bounce && i !== lastBounce && local > 0.6) {
          lastBounce = i;
          if (window.tg && tg.HapticFeedback) {
            try { tg.HapticFeedback.impactOccurred("light"); } catch (_) {}
          }
        }
        requestAnimationFrame(frame);
      }
      requestAnimationFrame(frame);
    });
  }
  async function openPlinko() {
    try {
      await ensurePlinkoConfig();
      $("plinkoBalance").textContent = fmtStars((state.user && state.user.balance) || 0);
      $("plinkoResult").classList.add("hidden");
      showError("plinkoError", "");
      const ctx = $("plinkoCanvas").getContext("2d");
      drawPlinkoBoard(ctx, PLINKO_CFG, null, -1);
      $("plinkoModal").classList.remove("hidden");
    } catch (e) {
      showError("plinkoError", e.message || "Не удалось открыть Plinko");
      $("plinkoModal").classList.remove("hidden");
    }
  }
  function closePlinko() {
    $("plinkoModal").classList.add("hidden");
  }
  $("gamePlinkoCard").addEventListener("click", openPlinko);
  $("plinkoClose").addEventListener("click", closePlinko);
  document.querySelector("#plinkoModal .modal__backdrop")
    .addEventListener("click", closePlinko);
  document.querySelectorAll('#plinkoModal [data-plinko-bet]').forEach(b => {
    b.addEventListener("click", () => { $("plinkoBet").value = b.dataset.plinkoBet; });
  });
  $("plinkoPlayBtn").addEventListener("click", async () => {
    if (state.plinko.busy) return;
    if (!state.user || !state.user.id) return;
    const bet = Number($("plinkoBet").value);
    showError("plinkoError", "");
    if (!Number.isFinite(bet) || bet <= 0) {
      showError("plinkoError", "Введите ставку больше 0.");
      return;
    }
    if (bet > (state.user.balance || 0)) {
      showError("plinkoError", "Недостаточно звёзд для ставки.");
      return;
    }
    const btn = $("plinkoPlayBtn");
    state.plinko.busy = true;
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "Падает…";
    $("plinkoResult").classList.add("hidden");
    try {
      const r = await fetch("/api/plinko/play", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: state.user.id, bet }),
      });
      const data = await r.json();
      if (!r.ok || !data.ok) {
        showError("plinkoError", data.message || "Не удалось сыграть.");
        return;
      }
      await animatePlinkoDrop(data.slot, data.path);
      state.user.balance = data.new_balance;
      renderUser(state.user);
      $("plinkoBalance").textContent = fmtStars(state.user.balance);
      const profit = data.payout - bet;
      const res = $("plinkoResult");
      res.classList.remove("hidden");
      res.classList.toggle("plinko-result--win", profit > 0);
      res.classList.toggle("plinko-result--loss", profit <= 0);
      res.textContent = profit > 0
        ? `🎉 x${data.multiplier} → +${fmtStars(profit)} ★`
        : (profit === 0
            ? `Возврат: x${data.multiplier}`
            : `x${data.multiplier} → −${fmtStars(-profit)} ★`);
    } catch (e) {
      showError("plinkoError", "Ошибка соединения.");
    } finally {
      state.plinko.busy = false;
      btn.disabled = false;
      btn.textContent = old;
    }
  });

  init();
})();
