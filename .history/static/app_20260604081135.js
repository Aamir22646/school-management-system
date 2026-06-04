function $(id){ return document.getElementById(id); }

function setClock(){
  const el = $("liveTime");
  if(!el) return;
  const now = new Date();
  const dateStr = now.toLocaleDateString();
  const timeStr = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  el.textContent = `${dateStr} ${timeStr}`;
}

window.addEventListener("DOMContentLoaded", () => {

  // Sidebar (mobile)
  const sidebar = $("sidebar");
  const overlay = $("sidebarOverlay");
  const menuBtn = $("menuBtn");
  const closeBtn = $("sidebarCloseBtn");

  if(menuBtn && sidebar && overlay){
    menuBtn.addEventListener("click", () => {
      sidebar.classList.add("open");
      overlay.classList.add("show");
    });
  }
  if(closeBtn && sidebar && overlay){
    closeBtn.addEventListener("click", () => {
      sidebar.classList.remove("open");
      overlay.classList.remove("show");
    });
  }
  if(overlay){
    overlay.addEventListener("click", () => {
      if(sidebar) sidebar.classList.remove("open");
      overlay.classList.remove("show");
    });
  }

  // Live clock
  setClock();
  setInterval(setClock, 1000 * 20);

  // Loading indicator
  document.querySelectorAll("form[data-loading='true']").forEach(form => {
    const btn = form.querySelector("button[type='submit']");
    if(!btn) return;

    form.addEventListener("submit", () => {
      btn.disabled = true;
      btn.dataset.originalText = btn.textContent;
      btn.innerHTML = "<span class='loading-inline'><span class='spinner'></span> Saving...</span>";
    });

    form.addEventListener("invalid", () => {
      if(btn.dataset.originalText) {
        btn.disabled = false;
        btn.innerHTML = btn.dataset.originalText;
      }
    }, true);
  });

  // Flash dismiss
  document.querySelectorAll("[data-dismiss='flash']").forEach(x => {
    x.addEventListener("click", () => {
      const box = x.closest(".flash");
      if(box) box.remove();
    });
  });

  function debounce(fn, wait){
    let t = null;
    return function(...args){
      if(t) clearTimeout(t);
      t = setTimeout(() => fn.apply(this, args), wait);
    }
  }

  async function loadSuggestions(input, container, apiUrl, paramsBuilder){
    const q = (input.value || "").trim();

    if(!q){
      container.hidden = true;
      container.innerHTML = "";
      return;
    }

    try{
      const params = paramsBuilder ? paramsBuilder(q) : { q };
      const url = apiUrl + "?" + new URLSearchParams(params).toString();

      const res = await fetch(url, { headers: { "Accept": "application/json" } });
      const data = await res.json();
      const results = data.results || [];

      if(results.length === 0){
        container.hidden = true;
        container.innerHTML = "";
        return;
      }

      container.innerHTML = results.map(r => {

        if(input.dataset.suggest === "students"){
          const cls = r.class_name ? r.class_name : "";
          return `
            <a class="suggest-item" data-id="${r.id}" href="/students?id=${encodeURIComponent(r.id)}">
              <div class="suggest-main">
                <div class="suggest-title">${r.name}</div>
                <div class="suggest-sub">Roll: ${r.roll_number}${cls ? " • " + cls : ""}</div>
              </div>
              <i class="fa-solid fa-arrow-right" style="color: var(--primary);"></i>
            </a>
          `;
        }

        if(input.dataset.suggest === "teachers"){
          return `
            <a class="suggest-item" data-id="${r.id}" href="/teachers?id=${encodeURIComponent(r.id)}">
              <div class="suggest-main">
                <div class="suggest-title">${r.name}</div>
                <div class="suggest-sub">${r.subject || ""}</div>
              </div>
              <i class="fa-solid fa-arrow-right" style="color: var(--primary);"></i>
            </a>
          `;
        }

        return "";
      }).join("");

      container.hidden = false;

    }catch(e){
      container.hidden = true;
      container.innerHTML = "";
    }
  }

  document.querySelectorAll("input[data-suggest]").forEach(input => {
    const containerId = input.dataset.suggestContainer;
    if(!containerId) return;

    const container = $(containerId);
    if(!container) return;

    const apiUrl = input.dataset.suggest === "students"
      ? "/api/students/suggest"
      : "/api/teachers/suggest";

    const paramsBuilder = (q) => {
      if(input.dataset.suggest === "students"){
        const classSelect = document.querySelector("select[name='class_id']");
        return { q, class_id: classSelect ? classSelect.value : "" };
      }
      return { q };
    };

    let hideTimer = null;

    input.addEventListener("input", debounce(() => {
      loadSuggestions(input, container, apiUrl, paramsBuilder);
    }, 220));

    // FIXED BLUR (race condition solved)
    input.addEventListener("blur", () => {
      hideTimer = setTimeout(() => {
        container.hidden = true;
        hideTimer = null;
      }, 200);
    });

    // Fixed click handling (event delegation)
    // Use pointerdown to capture selection before input blur/hide; keep click as fallback
    function handleSuggestSelection(event){
      const item = event.target.closest(".suggest-item");
      if (!item) return false;
      try{ event.preventDefault(); }catch(e){}
      const id = item.getAttribute("data-id");
      if (!id) return false;

      // Clear hide timer to prevent container from hiding before navigation
      if (hideTimer) {
        clearTimeout(hideTimer);
        hideTimer = null;
      }

      const target = input.dataset.suggest === "students"
        ? `/students?id=${encodeURIComponent(id)}`
        : `/teachers?id=${encodeURIComponent(id)}`;

      window.location.href = target;
      return true;
    }

    container.addEventListener("pointerdown", (event) => {
      handleSuggestSelection(event);
    });

    container.addEventListener("click", (event) => {
      handleSuggestSelection(event);
    });

  });

});