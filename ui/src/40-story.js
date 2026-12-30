  // --- Story Renderer (with Inline Swipe Carousel + Edit / Delete / Fork) ---
  function renderStory(forceScroll = false) {
    const active = state.data?.active;
    const scroll = $('storyScroll');
    if (!active) {
      scroll.innerHTML = `
        <div class="empty">
          <div style="font-size:15px;font-weight:650;color:var(--color-text-primary);">Your RP Vault is Ready</div>
          <div>Create a scenario right here in the HUD — no external apps required.</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-top:4px;">
            <button id="btnEmptyQuickNew" class="btn btn-primary">+ Quick Create Scenario</button>
            ${state.canSendMessage ? '<button id="btnEmptyNew" class="btn">✦ Guided Setup (/new-scenario)</button>' : ''}
          </div>
        </div>`;
      const bq = $('btnEmptyQuickNew');
      if (bq) bq.onclick = (e) => { e.stopPropagation(); setHudPopover('newScenario'); };
      const b = $('btnEmptyNew');
      if (b) b.onclick = () => sendChat('/new-scenario');
      return;
    }

    const turns = active.turns || [];
    if (!turns.length) {
      scroll.innerHTML = `
        <div class="empty">
          <div style="font-weight:650;color:var(--color-text-primary);">${esc(active.overview?.scenario || active.slug)}</div>
          <div>No turns in this session yet.</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-top:4px;">
            ${state.canSendMessage ? '<button id="btnEmptyStart" class="btn btn-primary">✦ Generate Opening (/start-session)</button>' : ''}
            <button id="btnEmptyBlankSess" class="btn">+ Blank Session File</button>
          </div>
        </div>`;
      const bs = $('btnEmptyStart');
      if (bs) bs.onclick = () => { markAwaitingNarrator(); sendChat(`/start-session ${active.slug} [HUD]`); };
      const bb = $('btnEmptyBlankSess');
      if (bb) bb.onclick = async () => {
        const res = await callTool('ui_create_session', { scenario: active.slug, title: 'Session' });
        if (res?.dashboard) { applyDashboard(res.dashboard); showToast('Created blank session'); }
      };
      state.lastRenderedTurnsKey = `${active.slug}:${active.current_session}:0`;
      return;
    }

    const castList = active.overview?.cast || [];
    const registry = buildCastRegistry(castList);
    const swipeCounts = active.swipe_counts || {};
    const turnMetrics = active.turn_metrics || {};
    const turnImages = active.turn_images || {};
    const last = turns[turns.length - 1];
    const turnsKey = `${active.slug}:${active.current_session}:${turns.length}:${last?.index}:${(last?.content || '').length}`;
    const shouldScroll = forceScroll || turnsKey !== state.lastRenderedTurnsKey;
    state.lastRenderedTurnsKey = turnsKey;

    const st = active.overview?.state || {};
    const feats = getActiveFeatures(active.overview);
    const hasVisuals = feats.has('backdrops');
    const presentSlugs = new Set(Array.isArray(st.present_cast) ? st.present_cast : []);
    const sceneStartTurn = Number(st.scene_start_turn || 1);
    const digests = Array.isArray(st.scene_digests) ? st.scene_digests : [];
    const digestByEndTurn = new Map();
    digests.forEach((d) => {
      const k = Number(d.end_turn || 0);
      if (!digestByEndTurn.has(k)) digestByEndTurn.set(k, []);
      digestByEndTurn.get(k).push(d);
    });

    const prevScrollTop = scroll.scrollTop;
    const lastNarrIdx = [...turns].reverse().find((x) => x.role === 'Narrator' || x.role === 'Opening')?.index ?? -1;

    const cardsHtml = turns.map((t) => {
      const roleLow = String(t.role || '').toLowerCase();
      const cls = `role-${roleLow}`;
      const isNarr = roleLow === 'narrator' || roleLow === 'opening';
      const archivedCount = Number(swipeCounts[String(t.index)] || 0);
      const totalTakes = archivedCount + 1;
      const isEditing = state.editingTurnIndex === t.index;
      const isConfirmDel = state.confirmDeleteTurnIndex === t.index;
      const metric = (isNarr && state.showTelemetry) ? (turnMetrics[String(t.index)] || null) : null;
      const isTokOpen = Boolean(metric && state.openTokenTurns[t.index]);

      const tokPillHtml = metric ? renderTokenPill(metric, t.index, isTokOpen) : '';
      const tokBreakdownHtml = (metric && isTokOpen) ? renderTokenBreakdown(metric, t.index) : '';

      const swipeHtml = (isNarr && archivedCount > 0)
        ? `<span class="swipe-nav" title="Browse archived takes (zero LLM tokens)">
             <button class="sw-prev" data-idx="${t.index}">◀</button>
             <span>1/${totalTakes}</span>
             <button class="sw-next" data-idx="${t.index}">▶</button>
           </span>`
        : '';
      const regenBtn = (isNarr && t.index === lastNarrIdx && state.canSendMessage)
        ? `<button class="act-btn act-regen" data-idx="${t.index}" title="Generate a fresh /swipe">↻</button>`
        : '';
      const turnImgInfo = turnImages[String(t.index)] || null;
      const povSnapBtn = (isNarr && state.canSendMessage && (hasVisuals || Boolean(turnImgInfo?.file)))
        ? `<button class="act-btn act-pov-snap" data-idx="${t.index}" title="${turnImgInfo ? `Regenerate scene illustration for Turn #${t.index}` : `Generate scene illustration for Turn #${t.index}`}">📷</button>`
        : '';
      const turnCgHtml = turnImgInfo?.file
        ? `<div class="turn-cg-wrap">
             <div class="turn-cg-frame turn-cg-open" data-idx="${t.index}" data-file="${esc(turnImgInfo.file)}" data-mtime="${esc(turnImgInfo.mtime || 0)}" title="Click to expand POV scene">
               <img class="turn-cg-img" style="display:none;" alt="POV scene for Turn #${t.index}" />
               <div class="turn-cg-loading">Loading POV scene…</div>
               <div class="turn-cg-overlay">
                 ${state.canSendMessage ? `<button class="turn-cg-btn turn-cg-regen" data-idx="${t.index}" title="Regenerate POV image">↻</button>` : ''}
                 <button class="turn-cg-btn danger turn-cg-del" data-idx="${t.index}" data-file="${esc(turnImgInfo.file)}" title="Remove POV image">×</button>
               </div>
             </div>
           </div>`
        : '';

      const bodyHtml = isEditing
        ? `<div class="inline-edit-wrap">
             <textarea id="editTurnArea">${esc(t.content)}</textarea>
             <div class="dock-row" style="justify-content:flex-end;">
               <button class="btn btn-xs edit-cancel">Cancel</button>
               <button class="btn btn-xs btn-primary edit-save" data-idx="${t.index}">Save Turn</button>
             </div>
           </div>`
        : `<div class="turn-body">${formatTurnBody(t.content, t.role, registry, t.index >= sceneStartTurn ? presentSlugs : null)}</div>`;

      const confirmHtml = isConfirmDel
        ? `<div class="confirm-bar">
             <span>Remove #${t.index}? (Backed up to _swipes)</span>
             <span class="spacer"></span>
             <button class="btn btn-xs btn-danger del-one" data-idx="${t.index}">Delete Turn</button>
             <button class="btn btn-xs btn-danger del-rewind" data-idx="${t.index}">Rewind Here</button>
             <button class="btn btn-xs del-cancel">Cancel</button>
           </div>`
        : '';

      const turnCard = `
        <article class="turn-card ${cls}" data-turn="${t.index}">
          <div class="turn-head">
            <span class="turn-head-left">
              <span>${esc(t.role)} · #${t.index}</span>
              ${t.meta ? `<span style="font-weight:400;opacity:0.75;">${esc(t.meta)}</span>` : ''}
            </span>
            <span class="turn-actions ${(archivedCount > 0 || isEditing || isConfirmDel || isTokOpen) ? 'always-visible' : ''}">
              ${tokPillHtml}
              ${swipeHtml}
              ${povSnapBtn}
              ${regenBtn}
              <button class="act-btn act-edit" data-idx="${t.index}" title="Edit turn inline">✎</button>
              <button class="act-btn act-fork" data-idx="${t.index}" title="Fork session from Turn #${t.index}">⑂</button>
              <button class="act-btn danger act-del" data-idx="${t.index}" title="Delete or rewind from Turn #${t.index}">⌫</button>
            </span>
          </div>
          ${tokBreakdownHtml}
          ${bodyHtml}
          ${turnCgHtml}
          ${confirmHtml}
        </article>`;

      const endedScenes = digestByEndTurn.get(Number(t.index)) || [];
      const dividers = endedScenes.map((d) => {
        const wit = Array.isArray(d.witnesses) && d.witnesses.length ? ` · Witnesses: ${d.witnesses.join(', ')}` : '';
        const dt = d.time || d.date || '';
        const segsHtml = (Array.isArray(d.segments) && d.segments.length)
          ? d.segments.map((s) => {
              const sw = Array.isArray(s.witnesses) && s.witnesses.length ? s.witnesses.join(', ') : 'all';
              const sr = (s.start_turn && s.end_turn) ? ` · #${s.start_turn}–${s.end_turn}` : '';
              const stitle = s.title ? `${s.title} — ` : '';
              return `<div style="margin-bottom:6px;"><div style="font-size:10.5px;color:var(--muted);margin-bottom:2px;">${esc(stitle)}Witnesses: ${esc(sw)}${esc(sr)}</div>${esc(s.summary || '')}</div>`;
            }).join('')
          : `${wit ? `<div style="font-size:10.5px;color:var(--muted);margin-bottom:4px;">${esc(wit.slice(3))}</div>` : ''}${esc(d.summary || '')}`;
        return `
        <details class="scene-break-card">
          <summary>
            <span>✦ Scene ${esc(d.scene)}: ${esc(d.title || 'Scene Break')}</span>
            <span style="color:var(--muted);font-weight:400;">${dt ? `${esc(dt)} · ` : ''}#${esc(d.start_turn)}–${esc(d.end_turn)}</span>
          </summary>
          <div class="scene-break-body">${segsHtml}</div>
        </details>`;
      }).join('');
      return turnCard + dividers;
    }).join('');

    const elapsedSec = state.awaitingNarrator ? Math.max(0, Math.floor((Date.now() - state.awaitingStartedAt) / 1000)) : 0;
    const pendingHtml = state.awaitingNarrator
      ? `<article class="turn-card role-pending">
           <span class="typing-dots"><span></span><span></span><span></span></span>
           <span>Narrator is writing the next beat…</span>
           <span id="pendingElapsed" style="margin-left:auto;font-size:11px;color:var(--muted);">${elapsedSec}s</span>
         </article>`
      : '';

    scroll.innerHTML = cardsHtml + pendingHtml;
    // Hydrate cached/available portraits onto inline SMS thread headers
    const portraits = active.portraits_info || {};
    scroll.querySelectorAll('.sms-avatar[data-sms-slug]').forEach((av) => {
      const cSlug = av.dataset.smsSlug;
      const pInfo = portraits[cSlug];
      if (!pInfo) return;
      const entry = registry.bySlug[cSlug];
      hydratePortraitEl(av, active.slug, cSlug, pInfo.mtime || 0, (entry?.name || cSlug).charAt(0).toUpperCase(), entry?.color || '');
    });
    scroll.querySelectorAll('.turn-cg-frame[data-file]').forEach((frame) => {
      hydrateTurnImageEl(frame, active.slug, frame.dataset.file, Number(frame.dataset.mtime || 0), Number(frame.dataset.idx || 0));
    });
    bindTurnActions();
    if (!state.editingTurnIndex) {
      scroll.scrollTop = shouldScroll ? scroll.scrollHeight : prevScrollTop;
    }
  }

  function formatTokShort(n) {
    const v = Number(n || 0);
    if (v >= 1000000) return `${(v / 1000000).toFixed(2)}M`;
    if (v >= 100000) return `${Math.round(v / 1000)}k`;
    if (v >= 1000) return `${(v / 1000).toFixed(1)}k`;
    return String(v);
  }
  function formatTokExact(n) {
    return Number(n || 0).toLocaleString();
  }
  function tokenCacheTier(pct) {
    const p = Number(pct || 0);
    if (p >= 75) return 'cache-high';
    if (p >= 40) return 'cache-mid';
    return 'cache-low';
  }
  function renderTokenPill(m, turnIdx, isOpen) {
    const tier = tokenCacheTier(m.cache_pct);
    const total = formatTokShort(m.total_tokens);
    const tip = `${formatTokExact(m.total_tokens)} total tokens (${m.cache_pct}% cached · ${formatTokShort(m.peak_context)} peak ctx · ${m.step_count} calls) — click for breakdown`;
    return `<button class="tok-pill ${tier}" data-idx="${turnIdx}" title="${esc(tip)}" aria-expanded="${isOpen ? 'true' : 'false'}"><span class="tok-dot"></span><span>${esc(total)}</span></button>`;
  }
  function renderTokenBreakdown(m, turnIdx) {
    const tot = Math.max(1, Number(m.total_tokens || 0));
    const cac = Number(m.cache_read_tokens || 0);
    const fr = Number(m.input_tokens || 0);
    const out = Number(m.output_tokens || 0);
    const pCache = (cac * 100 / tot).toFixed(1);
    const pFresh = (fr * 100 / tot).toFixed(1);
    const pOut = (out * 100 / tot).toFixed(1);
    const tier = tokenCacheTier(m.cache_pct);
    const cacheLabel = m.cache_pct >= 75 ? 'Mostly cached' : (m.cache_pct >= 40 ? 'Mixed cache' : 'Mostly uncached');
    const steps = Array.isArray(m.steps) ? m.steps : [];
    const stepsHtml = steps.map((st, idx) => `
      <div class="tok-step-row">
        <span class="tok-step-lbl">#${idx + 1} ${esc(st.label || 'step')}</span>
        <span>${formatTokShort(st.context)} ctx · ${formatTokShort(st.cached)} cache · ${formatTokShort(st.fresh)} fresh · ${formatTokShort(st.output)} out</span>
      </div>`).join('');
    const hadRedundantRead = m.pre_injected && steps.some((st) => String(st.label || '').includes('read_warm_turn'));
    const hookBadge = m.pre_injected
      ? (m.step_count === 1
        ? `<span class="tok-pill cache-hi" style="cursor:default;pointer-events:none;">⚡ 1-call hook</span>`
        : (!hadRedundantRead
          ? `<span class="tok-pill cache-hi" style="cursor:default;pointer-events:none;">⚡ 1-call + oracle</span>`
          : `<span class="tok-pill cache-mid" style="cursor:default;pointer-events:none;">⚠ pre + ${m.step_count} calls</span>`))
      : '';
    return `
      <div class="tok-breakdown">
        <div class="tok-bd-head">
          <span style="display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <strong>${formatTokExact(m.total_tokens)} tok</strong>
            <span class="tok-pill ${tier}" style="cursor:default;pointer-events:none;"><span class="tok-dot"></span>${m.cache_pct}% · ${cacheLabel}</span>
            ${hookBadge}
            <span style="color:var(--muted);">Peak ctx: ${formatTokExact(m.peak_context)} · ${m.step_count} call${m.step_count === 1 ? '' : 's'}${m.model ? ` · ${esc(m.model)}` : ''}</span>
          </span>
          <button class="act-btn tok-close" data-idx="${turnIdx}" title="Close breakdown">✕</button>
        </div>
        <div class="tok-bd-bar" title="Cache ${pCache}% · Fresh ${pFresh}% · Output ${pOut}%">
          <div class="seg-cache" style="width:${pCache}%"></div>
          <div class="seg-fresh" style="width:${pFresh}%"></div>
          <div class="seg-out" style="width:${pOut}%"></div>
        </div>
        <div class="tok-bd-grid">
          <div class="tok-stat">
            <span class="tok-stat-lbl"><span style="width:6px;height:6px;border-radius:50%;background:#34d399;display:inline-block;"></span>Cache Read</span>
            <span class="tok-stat-val">${formatTokExact(cac)}</span>
          </div>
          <div class="tok-stat">
            <span class="tok-stat-lbl"><span style="width:6px;height:6px;border-radius:50%;background:#f2b968;display:inline-block;"></span>Fresh Input</span>
            <span class="tok-stat-val">${formatTokExact(fr)}</span>
          </div>
          <div class="tok-stat">
            <span class="tok-stat-lbl"><span style="width:6px;height:6px;border-radius:50%;background:#93b4ff;display:inline-block;"></span>Output</span>
            <span class="tok-stat-val">${formatTokExact(out)}</span>
          </div>
        </div>
        ${stepsHtml ? `<div class="tok-steps">${stepsHtml}</div>` : ''}
      </div>`;
  }

  function bindTurnActions() {
    const scroll = $('storyScroll');
    scroll.querySelectorAll('.tok-pill[data-idx]').forEach((b) => {
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        const idx = Number(b.dataset.idx);
        if (state.openTokenTurns[idx]) delete state.openTokenTurns[idx];
        else state.openTokenTurns[idx] = true;
        renderStory(false);
      });
    });
    scroll.querySelectorAll('.tok-close[data-idx]').forEach((b) => {
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        const idx = Number(b.dataset.idx);
        delete state.openTokenTurns[idx];
        renderStory(false);
      });
    });
    scroll.querySelectorAll('.act-edit').forEach((b) => {
      b.addEventListener('click', () => {
        state.editingTurnIndex = Number(b.dataset.idx);
        state.confirmDeleteTurnIndex = null;
        renderStory(false);
        $('editTurnArea')?.focus();
      });
    });
    scroll.querySelectorAll('.edit-cancel').forEach((b) => {
      b.addEventListener('click', () => {
        state.editingTurnIndex = null;
        renderStory(false);
      });
    });
    scroll.querySelectorAll('.edit-save').forEach((b) => {
      b.addEventListener('click', async () => {
        const idx = Number(b.dataset.idx);
        const val = $('editTurnArea')?.value ?? '';
        const res = await callTool('ui_edit_turn', {
          scenario: state.scenario,
          turn_index: idx,
          content: val,
          session_file: state.sessionFile,
        });
        if (res?.ok) {
          state.editingTurnIndex = null;
          await refreshDashboard();
          showToast(`Saved Turn #${idx}`);
        }
      });
    });
    scroll.querySelectorAll('.act-del').forEach((b) => {
      b.addEventListener('click', () => {
        const idx = Number(b.dataset.idx);
        state.confirmDeleteTurnIndex = state.confirmDeleteTurnIndex === idx ? null : idx;
        state.editingTurnIndex = null;
        renderStory(false);
      });
    });
    scroll.querySelectorAll('.del-cancel').forEach((b) => {
      b.addEventListener('click', () => {
        state.confirmDeleteTurnIndex = null;
        renderStory(false);
      });
    });
    scroll.querySelectorAll('.del-one').forEach((b) => {
      b.addEventListener('click', async () => {
        const idx = Number(b.dataset.idx);
        const res = await callTool('ui_delete_turn', {
          scenario: state.scenario,
          turn_index: idx,
          rewind: false,
          session_file: state.sessionFile,
        });
        if (res?.ok) {
          state.confirmDeleteTurnIndex = null;
          await refreshDashboard();
          showToast(`Deleted Turn #${idx} (backed up)`);
        }
      });
    });
    scroll.querySelectorAll('.del-rewind').forEach((b) => {
      b.addEventListener('click', async () => {
        const idx = Number(b.dataset.idx);
        const res = await callTool('ui_delete_turn', {
          scenario: state.scenario,
          turn_index: idx,
          rewind: true,
          session_file: state.sessionFile,
        });
        if (res?.ok) {
          state.confirmDeleteTurnIndex = null;
          await refreshDashboard();
          showToast(`Rewound to before Turn #${idx}`);
        }
      });
    });
    scroll.querySelectorAll('.act-fork').forEach((b) => {
      b.addEventListener('click', async () => {
        const idx = Number(b.dataset.idx);
        const res = await callTool('ui_fork_session', {
          scenario: state.scenario,
          from_turn_index: idx,
          session_file: state.sessionFile,
          switch_to: true,
        });
        if (res?.ok) {
          state.sessionFile = res.fork_file;
          await refreshDashboard({ sessionFile: res.fork_file });
          showToast(`Forked → ${res.fork_file}`);
        }
      });
    });
    scroll.querySelectorAll('.act-regen').forEach((b) => {
      b.addEventListener('click', async () => {
        if (!state.scenario || !state.canSendMessage) return;
        const nudge = consumeTransientNudge();
        markAwaitingNarrator();
        await sendChat(nudge ? `/swipe (${state.scenario}) [HUD] ${nudge}` : `/swipe (${state.scenario}) [HUD]`);
        showToast('Generating fresh swipe…');
      });
    });
    scroll.querySelectorAll('.act-pov-snap').forEach((b) => {
      b.addEventListener('click', async (e) => {
        e.stopPropagation();
        await requestTurnPovImage(Number(b.dataset.idx));
      });
    });
    scroll.querySelectorAll('.turn-cg-open').forEach((frame) => {
      frame.addEventListener('click', () => {
        const fname = frame.dataset.file;
        if (fname) openLightbox(`turnimg:${fname}`);
      });
    });
    scroll.querySelectorAll('.turn-cg-regen').forEach((b) => {
      b.addEventListener('click', async (e) => {
        e.stopPropagation();
        await requestTurnPovImage(Number(b.dataset.idx));
      });
    });
    scroll.querySelectorAll('.turn-cg-del').forEach((b) => {
      b.addEventListener('click', async (e) => {
        e.stopPropagation();
        const fname = b.dataset.file;
        if (!state.scenario || !fname) return;
        const res = await callTool('ui_delete_turn_image', { scenario: state.scenario, file: fname });
        if (res?.ok) {
          Object.keys(state.turnImageCache).forEach((k) => {
            if (k.startsWith(`${state.scenario}::${fname}::`)) delete state.turnImageCache[k];
          });
          await refreshDashboard();
          showToast(`Removed POV image for Turn #${b.dataset.idx}`);
        }
      });
    });
    const cycleSwipe = async (idx, dir) => {
      const listRes = await callTool('ui_list_swipes', {
        scenario: state.scenario,
        turn_index: idx,
        session_file: state.sessionFile,
      });
      const takes = listRes?.takes || [];
      if (takes.length < 2) return;
      // Pick first archived take (dir > 0) or last archived take (dir < 0)
      const pick = dir > 0 ? takes[1] : takes[takes.length - 1];
      const swapRes = await callTool('ui_select_swipe', {
        scenario: state.scenario,
        turn_index: idx,
        swipe_file: pick.id,
        session_file: state.sessionFile,
      });
      if (swapRes?.ok) {
        await refreshDashboard();
        showToast(`Swapped Turn #${idx} take`);
      }
    };
    scroll.querySelectorAll('.sw-prev').forEach((b) => b.addEventListener('click', () => cycleSwipe(Number(b.dataset.idx), -1)));
    scroll.querySelectorAll('.sw-next').forEach((b) => b.addEventListener('click', () => cycleSwipe(Number(b.dataset.idx), 1)));
  }

