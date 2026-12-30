  // --- Drawer 1: Cast & Lore ---
  function parseRelScore(raw) {
    if (raw === null || raw === undefined || typeof raw === 'boolean' || raw === '') return null;
    const n = Number(raw);
    if (!Number.isFinite(n)) return null;
    return Math.max(0, Math.min(100, Math.round(n)));
  }

  function resolveRelationshipTier(score, kind) {
    const val = parseRelScore(score);
    if (val === null) return null;
    const bands = kind === 'romance'
      ? [[80, 'Devoted'], [60, 'Intimate'], [40, 'Flirtatious'], [20, 'Spark'], [0, 'Platonic']]
      : [[80, 'Confidant'], [60, 'Close Friend'], [40, 'Friendly'], [20, 'Acquaintance'], [0, 'Stranger']];
    for (const [minVal, label] of bands) {
      if (val >= minVal) return label;
    }
    return bands[bands.length - 1][1];
  }

  function hasRelationshipData(item) {
    if (!item || String(item.type || '').toLowerCase() === 'pc') return false;
    return parseRelScore(item.friendship) !== null || parseRelScore(item.romance) !== null;
  }

  function renderRelationshipBarsHtml(item, detailed = false) {
    const fVal = parseRelScore(item?.friendship);
    const rVal = parseRelScore(item?.romance);
    if (fVal === null && rVal === null) return '';
    const fTier = item?.friendship_tier || resolveRelationshipTier(fVal, 'friendship');
    const rTier = item?.romance_tier || resolveRelationshipTier(rVal, 'romance');
    const rows = [];
    if (fVal !== null) {
      rows.push(`
        <div class="rel-row" title="Friendship: ${fVal}/100 (${esc(fTier || '')})">
          <span class="rel-label">Friendship</span>
          <div class="rel-bar"><div class="rel-fill-friend" style="width:${fVal}%"></div></div>
          <span class="rel-val">${fVal}</span>
          ${fTier ? `<span class="rel-tier rel-tier-friend">${esc(fTier)}</span>` : ''}
        </div>`);
    }
    if (rVal !== null) {
      rows.push(`
        <div class="rel-row" title="Romance: ${rVal}/100 (${esc(rTier || '')})">
          <span class="rel-label">Romance</span>
          <div class="rel-bar"><div class="rel-fill-romance" style="width:${rVal}%"></div></div>
          <span class="rel-val">${rVal}</span>
          ${rTier ? `<span class="rel-tier rel-tier-romance">${esc(rTier)}</span>` : ''}
        </div>`);
    }
    let metaHtml = '';
    if (detailed) {
      const parts = [];
      if (item?.last_contact_date) {
        parts.push(`<span>Last contact: <strong>${esc(String(item.last_contact_date).slice(0, 10))}</strong></span>`);
      }
      if (item?.decay_exempt) {
        parts.push('<span class="chip">Decay exempt</span>');
      }
      if (parts.length) {
        metaHtml = `<div class="rel-submeta">${parts.join('')}</div>`;
      }
    }
    return `<div class="rel-meters">${rows.join('')}${metaHtml}</div>`;
  }

  function renderLore() {
    const active = state.data?.active;
    const list = $('loreList');
    $('btnToggleSecrets').textContent = state.showSecrets ? 'Secrets: Visible' : 'Secrets: Hidden';
    if (!active) {
      list.innerHTML = '<div class="empty">Select a scenario to browse its Lorebook.</div>';
      return;
    }
    if (state.searchResults !== null) {
      list.innerHTML = state.searchResults.length
        ? state.searchResults.map((r) => `
            <div class="lore-item" data-rel="${esc(r.rel_path)}">
              <div class="card-title"><span>${esc(r.title)}</span><span class="chip">${esc(r.category)}</span></div>
              <div style="font-size:11.5px;color:var(--muted);">${esc(r.snippet || '')}</div>
            </div>`).join('')
        : '<div class="empty">No matching vault entries.</div>';
      bindLoreClicks();
      return;
    }
    const ov = active.overview || {};
    const gmNoteEntries = state.showSecrets
      ? (ov.gm_notes || []).map((fname) => ({
          slug: fname.replace(/\.md$/i, ''),
          rel_path: `gm-notes/${fname}`,
          name: fname.replace(/\.md$/i, '').replace(/-/g, ' '),
          _cat: 'gm-notes',
          has_gm_secrets: true,
        }))
      : [];
    const scenarioDocEntry = state.loreCat === 'all'
      ? [{
          slug: 'scenario',
          rel_path: 'scenario.md',
          name: 'Scenario Premise & Settings',
          _cat: 'scenario',
          location: 'scenario.md',
        }]
      : [];
    const buckets = [
      ...scenarioDocEntry,
      ...(ov.cast || []).map((x) => ({ ...x, _cat: 'cast' })),
      ...(ov.lore || []).map((x) => ({ ...x, _cat: 'lore' })),
      ...(ov.threads || []).map((x) => ({ ...x, _cat: 'threads' })),
      ...(ov.chronicles || []).map((x) => ({ ...x, _cat: 'chronicle' })),
      ...gmNoteEntries,
    ];
    const filtered = state.loreCat === 'all' ? buckets : buckets.filter((x) => x._cat === state.loreCat);
    if (!filtered.length) {
      list.innerHTML = '<div class="empty">No entries here yet.</div>';
      return;
    }
    const castReg = buildCastRegistry(ov.cast || []);
    const portraits = active.portraits_info || {};
    const feats = getActiveFeatures(ov);
    const showRelMeters = feats.has('lifesim');
    list.innerHTML = filtered.map((item) => {
      const cSlug = String(item.slug || '').toLowerCase();
      const cColor = castReg.bySlug[item.slug]?.color || '#7cc4fa';
      const initial = String(item.name || item.slug || '?').trim().charAt(0).toUpperCase();
      const hasPortrait = item._cat === 'cast' && Boolean(portraits[cSlug]);
      const avatarHtml = item._cat === 'cast'
        ? `<span class="cast-avatar" data-cast-slug="${esc(cSlug)}" data-has-portrait="${hasPortrait ? '1' : '0'}" style="border-color:${cColor};background:${cColor};">${esc(initial)}</span>`
        : '';
      const relHtml = (showRelMeters && item._cat === 'cast' && hasRelationshipData(item))
        ? renderRelationshipBarsHtml(item, false)
        : '';
      return `
        <div class="lore-item" data-rel="${esc(item.rel_path)}">
          <div class="card-title">
            <span style="display:inline-flex;align-items:center;min-width:0;">${avatarHtml}<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(item.name)}</span></span>
            <span class="chip">${esc(item._cat)}</span>
          </div>
          <div class="lore-meta">
            ${item.mood ? `<span>Mood: <strong>${esc(item.mood)}</strong></span>` : ''}
            ${item.location ? `<span>· ${esc(item.location)}</span>` : ''}
            ${item.always_include ? '<span class="chip chip-accent">Always On</span>' : ''}
            ${hasPortrait ? '<span>🖼 Portrait</span>' : ''}
            ${item.has_gm_secrets ? '<span>🔒 Secrets</span>' : ''}
          </div>
          ${relHtml}
        </div>`;
    }).join('');
    list.querySelectorAll('.cast-avatar[data-has-portrait="1"]').forEach((av) => {
      const cSlug = av.dataset.castSlug;
      const pInfo = portraits[cSlug];
      if (!pInfo) return;
      const cColor = castReg.bySlug[cSlug]?.color || '#7cc4fa';
      const init = String(castReg.bySlug[cSlug]?.name || cSlug).trim().charAt(0).toUpperCase();
      hydratePortraitEl(av, active.slug, cSlug, pInfo.mtime || 0, init, cColor);
      av.style.cursor = 'pointer';
      av.title = 'Click to view full portrait';
      av.addEventListener('click', (e) => {
        e.stopPropagation();
        openLightbox(`portrait:${cSlug}`);
      });
    });
    bindLoreClicks();
  }

  function bindLoreClicks() {
    $('loreList').querySelectorAll('.lore-item').forEach((el) => {
      el.addEventListener('click', () => openEntryOverlay(el.dataset.rel));
    });
  }

  function getEntryCastSlug(entry) {
    const rel = String(entry?.rel_path || '');
    if (!rel.startsWith('cast/')) return null;
    return rel.replace(/^cast\//, '').replace(/\.md$/i, '').toLowerCase();
  }

  function renderEntryPortraitSection(entry) {
    const box = $('entryPortraitBox');
    const btnGen = $('btnGenPortrait');
    const active = state.data?.active;
    const castSlug = getEntryCastSlug(entry);
    if (!castSlug || !active) {
      box.style.display = 'none';
      box.innerHTML = '';
      btnGen.style.display = 'none';
      return;
    }
    const portraits = active.portraits_info || {};
    const pInfo = portraits[castSlug];
    const charName = entry.frontmatter?.name || entry.frontmatter?.title || castSlug;
    btnGen.style.display = state.canSendMessage ? '' : 'none';
    btnGen.textContent = pInfo ? '↻ Portrait' : '✨ Portrait';
    btnGen.title = pInfo ? `Regenerate portrait for ${charName}` : `Generate & cache portrait for ${charName}`;

    if (pInfo) {
      box.style.display = 'block';
      box.innerHTML = `
        <div class="entry-portrait-preview" id="entryPortraitClick" title="Click to expand full portrait">
          <div style="padding:26px;font-size:11.5px;color:var(--muted);">Loading portrait...</div>
          <span class="entry-portrait-hint">⤢ Expand</span>
        </div>`;
      fetchPortraitUri(active.slug, castSlug, pInfo.mtime || 0).then((uri) => {
        const preview = $('entryPortraitClick');
        if (!preview || state.drawerEntry?.rel_path !== entry.rel_path) return;
        if (uri) {
          preview.innerHTML = `<img src="${uri}" alt="${esc(charName)}" /><span class="entry-portrait-hint">⤢ Expand</span>`;
          preview.addEventListener('click', () => openLightbox(`portrait:${castSlug}`));
        } else {
          preview.innerHTML = `<div style="padding:14px;font-size:11.5px;color:var(--muted);">Portrait unavailable.</div>`;
        }
      });
    } else if (state.canSendMessage) {
      box.style.display = 'block';
      box.innerHTML = `
        <div class="entry-portrait-empty">
          <span>No portrait cached for <strong>${esc(charName)}</strong> yet.</span>
          <button id="btnInlineGenPortrait" class="btn btn-xs">✨ Generate</button>
        </div>`;
      const inlineBtn = $('btnInlineGenPortrait');
      if (inlineBtn) inlineBtn.addEventListener('click', () => requestPortrait(castSlug, charName));
    } else {
      box.style.display = 'none';
      box.innerHTML = '';
    }
  }

  function renderEntryRelationshipSection(entry) {
    const box = $('entryRelBox');
    if (!box) return;
    const active = state.data?.active;
    const ov = active?.overview;
    const feats = getActiveFeatures(ov);
    const castSlug = getEntryCastSlug(entry);
    if (!feats.has('lifesim') || !castSlug || !entry) {
      box.style.display = 'none';
      box.innerHTML = '';
      return;
    }
    const fm = entry.frontmatter || {};
    const ovCast = (ov?.cast || []).find((c) => String(c.slug || '').toLowerCase() === castSlug) || {};
    const merged = {
      type: fm.type || ovCast.type || 'npc',
      friendship: fm.friendship !== undefined ? fm.friendship : ovCast.friendship,
      romance: fm.romance !== undefined ? fm.romance : ovCast.romance,
      friendship_tier: fm.friendship !== undefined ? resolveRelationshipTier(fm.friendship, 'friendship') : ovCast.friendship_tier,
      romance_tier: fm.romance !== undefined ? resolveRelationshipTier(fm.romance, 'romance') : ovCast.romance_tier,
      last_contact_date: fm.last_contact_date !== undefined ? fm.last_contact_date : ovCast.last_contact_date,
      decay_exempt: fm.decay_exempt !== undefined ? Boolean(fm.decay_exempt) : Boolean(ovCast.decay_exempt),
    };
    if (!hasRelationshipData(merged)) {
      box.style.display = 'none';
      box.innerHTML = '';
      return;
    }
    box.style.display = 'block';
    box.innerHTML = `<div class="section-label" style="margin-bottom:4px;">Relationship</div>${renderRelationshipBarsHtml(merged, true)}`;
  }

  async function openEntryOverlay(relPath) {
    if (!state.scenario || !relPath) return;
    const res = await callTool('ui_read_entry', { scenario: state.scenario, rel_path: relPath, include_gm_secrets: state.showSecrets });
    if (!res) return;
    state.drawerEntry = res;
    state.drawerEditing = false;
    $('entryTitle').textContent = res.frontmatter?.name || res.frontmatter?.title || res.rel_path;
    $('entryMeta').textContent = `${res.rel_path}${res.has_gm_secrets && !state.showSecrets ? ' · GM Secrets hidden' : ''}`;
    $('entryPreview').textContent = res.content || '';
    $('entryEditor').value = res.raw || '';
    $('entryPreview').style.display = 'block';
    $('entryEditor').style.display = 'none';
    $('btnSaveEntry').style.display = 'none';
    $('btnToggleEditEntry').textContent = 'Edit';
    $('btnPinEntry').style.display = state.canUpdateContext ? '' : 'none';
    if ($('entryDeleteConfirm')) $('entryDeleteConfirm').style.display = 'none';
    if ($('btnDeleteEntry')) {
      const canDel = Boolean(res.rel_path && res.rel_path.includes('/') && !res.rel_path.startsWith('sessions/'));
      $('btnDeleteEntry').style.display = canDel ? '' : 'none';
    }
    renderEntryPortraitSection(res);
    renderEntryRelationshipSection(res);
    $('entryOverlay').classList.add('open');
  }

  function closeEntryOverlay() {
    $('entryOverlay').classList.remove('open');
    const relBox = $('entryRelBox');
    if (relBox) {
      relBox.style.display = 'none';
      relBox.innerHTML = '';
    }
    state.drawerEntry = null;
    state.drawerEditing = false;
  }

  // --- Drawer 2: SVG Clocks, Calendar & Character Sheets ---
  function renderSheets() {
    const active = state.data?.active;
    const rsSel = $('newSheetRuleset');
    const rulesets = state.data?.rulesets || [];
    rsSel.innerHTML = rulesets.map((r) => `<option value="${esc(r.name)}">${esc(r.display_name || r.name)}</option>`).join('');
    if (!active) {
      $('clocksList').innerHTML = '<div style="color:var(--muted);font-size:12px;">Select a scenario first.</div>';
      $('eventsList').innerHTML = '';
      $('sheetsList').innerHTML = '';
      return;
    }
    const st = active.overview?.state || {};
    const clocks = st.clocks || [];
    $('clocksList').innerHTML = clocks.length
      ? clocks.map((c) => `
          <div class="clock-tile">
            ${renderRadialClockSvg(c.filled, c.segments)}
            <div class="clock-info">
              <div class="clock-name" title="${esc(c.name)}">${esc(c.name)}</div>
              <div style="display:flex;align-items:center;gap:4px;">
                <span style="font-size:11px;color:var(--muted);">${c.filled}/${c.segments}</span>
                <span class="spacer"></span>
                <button class="chaos-btn clock-delta" data-name="${esc(c.name)}" data-delta="-1">−</button>
                <button class="chaos-btn clock-delta" data-name="${esc(c.name)}" data-delta="1">+</button>
                <button class="chaos-btn clock-del" data-name="${esc(c.name)}" title="Remove">×</button>
              </div>
            </div>
          </div>`).join('')
      : '<div style="color:var(--muted);font-size:11.5px;">No active progress clocks.</div>';

    $('clocksList').querySelectorAll('.clock-delta').forEach((b) => {
      b.addEventListener('click', async () => {
        const res = await callTool('ui_update_world_state', { scenario: state.scenario, tick_clock: { name: b.dataset.name, delta: Number(b.dataset.delta) } });
        if (res?.state) { state.data.active.overview.state = res.state; renderSheets(); }
      });
    });
    $('clocksList').querySelectorAll('.clock-del').forEach((b) => {
      b.addEventListener('click', async () => {
        const res = await callTool('ui_update_world_state', { scenario: state.scenario, remove_clock: b.dataset.name });
        if (res?.state) { state.data.active.overview.state = res.state; renderSheets(); }
      });
    });

    const events = st.upcoming_events || [];
    $('eventsList').innerHTML = events.length
      ? events.map((ev) => `<span class="tag-chip">${esc(ev)}<button class="ev-del" data-ev="${esc(ev)}">×</button></span>`).join('')
      : '<span style="color:var(--muted);font-size:11.5px;">No scheduled plans yet.</span>';
    $('eventsList').querySelectorAll('.ev-del').forEach((b) => {
      b.addEventListener('click', async () => {
        const res = await callTool('ui_update_world_state', { scenario: state.scenario, remove_upcoming_event: b.dataset.ev });
        if (res?.state) { state.data.active.overview.state = res.state; renderSheets(); }
      });
    });

    const sheets = active.overview?.sheets || [];
    if (!sheets.length) {
      $('sheetsList').innerHTML = '<div style="color:var(--muted);font-size:11.5px;">Optional: create a character sheet for tracks &amp; stat checks.</div>';
      return;
    }
    $('sheetsList').innerHTML = sheets.map((sh) => {
      const statsHtml = Object.entries(sh.stats || {}).map(([k, v]) => {
        const sign = Number(v) >= 0 ? `+${v}` : String(v);
        return `<button class="stat-btn roll-stat" data-char="${esc(sh.slug)}" data-stat="${esc(k)}"><span>${esc(k)}</span><span class="stat-val">${sign}</span></button>`;
      }).join('');
      const tracksHtml = Object.entries(sh.tracks || {}).map(([tk, tv]) => {
        const cur = Number(tv?.current ?? 0), mx = Math.max(1, Number(tv?.max ?? 5));
        const pct = Math.min(100, Math.round((cur / mx) * 100));
        return `
          <div class="track-row">
            <span style="min-width:86px;font-size:11.5px;text-transform:capitalize;">${esc(tk.replace(/_/g, ' '))}</span>
            <div class="meter-bar"><div class="meter-fill" style="width:${pct}%"></div></div>
            <span style="font-size:11px;color:var(--muted);min-width:26px;text-align:right;">${cur}/${mx}</span>
            <button class="chaos-btn track-delta" data-char="${esc(sh.slug)}" data-track="${esc(tk)}" data-delta="-1">−</button>
            <button class="chaos-btn track-delta" data-char="${esc(sh.slug)}" data-track="${esc(tk)}" data-delta="1">+</button>
          </div>`;
      }).join('');
      const invHtml = (sh.inventory || []).map((item) => `<span class="tag-chip">${esc(item)}<button class="inv-del" data-char="${esc(sh.slug)}" data-item="${esc(item)}">×</button></span>`).join('');
      return `
        <div class="card" style="background:var(--surface-1);">
          <div class="card-title"><span>${esc(sh.name || sh.slug)}</span><span class="chip">${esc(sh.ruleset || 'custom')}</span></div>
          <div class="section-label">Stats (click to roll)</div>
          <div class="stat-grid">${statsHtml || '<span style="color:var(--muted);font-size:11px;">None</span>'}</div>
          <div class="section-label">Tracks</div>
          <div>${tracksHtml || '<span style="color:var(--muted);font-size:11px;">None</span>'}</div>
          <div class="section-label">Inventory</div>
          <div class="tag-list">${invHtml || '<span style="color:var(--muted);font-size:11px;">Empty</span>'}</div>
          <div class="dock-row">
            <input class="nudge-input inv-input" data-char="${esc(sh.slug)}" placeholder="Add item..." />
            <button class="btn btn-xs inv-add" data-char="${esc(sh.slug)}">+ Item</button>
          </div>
        </div>`;
    }).join('');

    $('sheetsList').querySelectorAll('.track-delta').forEach((b) => {
      b.addEventListener('click', async () => {
        const res = await callTool('ui_adjust_track', { scenario: state.scenario, character: b.dataset.char, track_name: b.dataset.track, delta: Number(b.dataset.delta) });
        if (res?.sheet) {
          const arr = state.data.active.overview.sheets;
          const idx = arr.findIndex((x) => x.slug === b.dataset.char);
          if (idx >= 0) arr[idx] = res.sheet;
          renderSheets();
        }
      });
    });
    $('sheetsList').querySelectorAll('.roll-stat').forEach((b) => {
      b.addEventListener('click', async () => {
        const res = await callTool('ui_roll_action', { action: 'check', scenario: state.scenario, params: { character: b.dataset.char, stat: b.dataset.stat } });
        if (res?.result) {
          if (res.roll_log) state.data.active.roll_log = res.roll_log;
          showToast(`${res.result.label}: ${res.result.total} → ${res.result.outcome}`);
          renderOracles();
        }
      });
    });
    $('sheetsList').querySelectorAll('.inv-add').forEach((b) => {
      b.addEventListener('click', async () => {
        const input = $('sheetsList').querySelector(`.inv-input[data-char="${b.dataset.char}"]`);
        const val = input?.value?.trim();
        if (!val) return;
        const res = await callTool('ui_modify_inventory', { scenario: state.scenario, character: b.dataset.char, add: [val] });
        if (res?.sheet) {
          const arr = state.data.active.overview.sheets;
          const idx = arr.findIndex((x) => x.slug === b.dataset.char);
          if (idx >= 0) arr[idx] = res.sheet;
          renderSheets();
        }
      });
    });
    $('sheetsList').querySelectorAll('.inv-del').forEach((b) => {
      b.addEventListener('click', async () => {
        const res = await callTool('ui_modify_inventory', { scenario: state.scenario, character: b.dataset.char, remove: [b.dataset.item] });
        if (res?.sheet) {
          const arr = state.data.active.overview.sheets;
          const idx = arr.findIndex((x) => x.slug === b.dataset.char);
          if (idx >= 0) arr[idx] = res.sheet;
          renderSheets();
        }
      });
    });
  }

