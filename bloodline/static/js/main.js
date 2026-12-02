/* BloodLine interactive UX and client-side validation helpers */

document.addEventListener("DOMContentLoaded", () => {
  // Mobile top navbar toggle
  const navToggle = document.querySelector("[data-nav-toggle]");
  const navLinks = document.querySelector("[data-nav-links]");
  if (navToggle && navLinks) {
    navToggle.addEventListener("click", () => {
      const expanded = navLinks.classList.toggle("is-open");
      navToggle.setAttribute("aria-expanded", String(expanded));
    });
  }

  // Responsive dashboard sidebar drawer
  const sidebarToggle = document.querySelector("[data-sidebar-toggle]");
  const sidebar = document.querySelector("[data-sidebar]");
  const backdrop = document.querySelector("[data-sidebar-backdrop]");

  const closeSidebar = () => {
    if (sidebar) sidebar.classList.remove("is-open");
    if (backdrop) backdrop.classList.remove("is-open");
    if (sidebarToggle) sidebarToggle.setAttribute("aria-expanded", "false");
  };

  if (sidebarToggle && sidebar) {
    sidebarToggle.addEventListener("click", () => {
      const opening = !sidebar.classList.contains("is-open");
      sidebar.classList.toggle("is-open", opening);
      if (backdrop) backdrop.classList.toggle("is-open", opening);
      sidebarToggle.setAttribute("aria-expanded", String(opening));
    });
  }
  if (backdrop) {
    backdrop.addEventListener("click", closeSidebar);
  }
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeSidebar();
    }
  });

  // Password visibility toggle buttons
  document.querySelectorAll("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-toggle-password");
      const input = targetId ? document.getElementById(targetId) : null;
      if (!input) return;
      const isPassword = input.type === "password";
      input.type = isPassword ? "text" : "password";
      btn.textContent = isPassword ? "Hide" : "Show";
    });
  });

  // Live password strength indicator on registration forms
  const regPassword = document.querySelector("[data-password-strength]");
  const meterEl = document.querySelector("[data-password-meter]");
  if (regPassword && meterEl) {
    const updateMeter = () => {
      const val = regPassword.value || "";
      const checks = [
        val.length >= 8,
        /[A-Z]/.test(val),
        /[a-z]/.test(val),
        /[0-9]/.test(val),
      ];
      const passed = checks.filter(Boolean).length;
      if (!val) {
        meterEl.textContent = "Use 8+ chars with uppercase, lowercase, and a number.";
      } else if (passed === 4) {
        meterEl.textContent = "Password strength: Strong";
      } else if (passed >= 2) {
        meterEl.textContent = "Password strength: Fair (include upper, lower, and number)";
      } else {
        meterEl.textContent = "Password strength: Weak";
      }
    };
    regPassword.addEventListener("input", updateMeter);
    updateMeter();
  }

  // Client-side validation for registration & inventory date forms
  document.querySelectorAll("form[data-validate-form]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const errorBox = form.querySelector("[data-form-error]");
      if (errorBox) {
        errorBox.textContent = "";
        errorBox.hidden = true;
      }

      const pw = form.querySelector("input[name='password']");
      const confirmPw = form.querySelector("input[name='confirm_password']");
      if (pw && confirmPw && pw.value !== confirmPw.value) {
        event.preventDefault();
        if (errorBox) {
          errorBox.textContent = "Passwords do not match.";
          errorBox.hidden = false;
        }
        confirmPw.focus();
        return;
      }

      const collectionInput = form.querySelector("input[name='collection_date']");
      const expiryInput = form.querySelector("input[name='expiry_date']");
      if (
        collectionInput &&
        expiryInput &&
        collectionInput.value &&
        expiryInput.value &&
        expiryInput.value < collectionInput.value
      ) {
        event.preventDefault();
        if (errorBox) {
          errorBox.textContent = "Expiry date cannot be earlier than collection date.";
          errorBox.hidden = false;
        }
        expiryInput.focus();
      }
    });
  });
});
