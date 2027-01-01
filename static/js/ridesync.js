// Shared progressive enhancements & helpers for RideSync

if (!Object.hasOwn(HTMLElement.prototype, "popover")) {
  import("https://unpkg.com/@oddbird/popover-polyfill@latest/dist/popover.min.js");
}

// Prevent viewing cached authenticated pages via browser back/forward or inactive tabs after logout
function initAuthHistoryGuard() {
  const authMeta = document.querySelector(
    'meta[name="ridesync-auth"][content="authenticated"]',
  );
  if (!authMeta) return;

  const loginUrl = authMeta.dataset.loginUrl || "/login/";
  const sessionUrl = authMeta.dataset.sessionUrl || "/api/auth/session-status/";
  let checking = false;
  let lastCheckedAt = 0;

  const verifySession = async (hideWhileChecking, force = false) => {
    const now = Date.now();
    if (checking || (!force && now - lastCheckedAt < 500)) return;
    checking = true;
    lastCheckedAt = now;

    if (hideWhileChecking) {
      document.documentElement.style.visibility = "hidden";
    }

    try {
      const res = await fetch(sessionUrl, {
        method: "GET",
        cache: "no-store",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      const data = res.ok ? await res.json().catch(() => null) : null;
      if (!data || !data.authenticated) {
        document.documentElement.style.visibility = "hidden";
        window.location.replace(loginUrl);
        return;
      }
      if (hideWhileChecking) {
        window.location.reload();
        return;
      }
      document.documentElement.style.visibility = "";
    } catch {
      if (hideWhileChecking) {
        window.location.replace(loginUrl);
      }
    } finally {
      checking = false;
    }
  };

  window.addEventListener("pageshow", (event) => {
    const navEntry = performance.getEntriesByType?.("navigation")?.[0];
    if (event.persisted) {
      verifySession(true, true);
    } else if (navEntry?.type === "back_forward") {
      verifySession(false, true);
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      verifySession(false);
    }
  });

  window.addEventListener("focus", () => {
    verifySession(false);
  });
}

initAuthHistoryGuard();

// Fallback light-dismiss for dialog[closedby="any"] in browsers lacking closedBy
if (!("closedBy" in HTMLDialogElement.prototype)) {
  const outside = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return (
      e.clientX < r.left ||
      e.clientX > r.right ||
      e.clientY < r.top ||
      e.clientY > r.bottom
    );
  };
  document.addEventListener("DOMContentLoaded", () => {
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => {
        pressedOutside = outside(e, dialog);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (pressedOutside && outside(e, dialog)) dialog.close();
      });
    }
  });
}

window.RideSync = {
  getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content) return meta.content;
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  },

  async postJson(url, payload) {
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": this.getCsrfToken(),
        "X-Requested-With": "XMLHttpRequest",
        Accept: "application/json",
      },
      body: JSON.stringify(payload || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || "Request failed");
    }
    return data;
  },

  showToast(message, tone = "success") {
    const toast = document.getElementById("ridesync-toast");
    const textEl = document.getElementById("ridesync-toast-text");
    const liveEl = document.getElementById("ridesync-live-announcer");
    if (!toast || !textEl) return;

    textEl.textContent = message;
    toast.dataset.tone = tone;
    if (liveEl) {
      liveEl.textContent = "";
      setTimeout(() => {
        liveEl.textContent = message;
      }, 40);
    }

    if (typeof toast.showPopover === "function") {
      try {
        toast.showPopover();
      } catch (_) {
        toast.hidden = false;
      }
    } else {
      toast.hidden = false;
    }

    clearTimeout(toast._hideTimer);
    toast._hideTimer = setTimeout(() => {
      if (toast.matches(":focus-within")) return;
      if (typeof toast.hidePopover === "function") {
        try {
          toast.hidePopover();
        } catch (_) {
          toast.hidden = true;
        }
      } else {
        toast.hidden = true;
      }
    }, 4500);
  },
};

document.addEventListener("DOMContentLoaded", () => {
  // Declarative modal triggers (also works on browsers without commandfor support)
  if (!("commandForElement" in HTMLButtonElement.prototype)) {
    document
      .querySelectorAll('button[command="show-modal"][commandfor]')
      .forEach((btn) => {
        btn.addEventListener("click", () => {
          const dlg = document.getElementById(btn.getAttribute("commandfor"));
          if (dlg && typeof dlg.showModal === "function") dlg.showModal();
        });
      });
  }

  // Mark all notifications read via AJAX
  const markReadForm = document.getElementById("mark-read-form");
  if (markReadForm) {
    markReadForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await window.RideSync.postJson(markReadForm.action, {});
        const badge = document.getElementById("notif-unread-badge");
        if (badge) badge.hidden = true;
        document
          .querySelectorAll(".notif-unread-dot")
          .forEach((d) => d.remove());
        window.RideSync.showToast("All notifications marked as read.");
      } catch (err) {
        markReadForm.submit();
      }
    });
  }
});
