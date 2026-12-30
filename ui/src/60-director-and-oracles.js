  // --- Drawer 3: Director, Features, Craft Packs & Live Memory Editors ---
  const openPackSlugs = new Set();

  function computePackPayloadFromActiveIds(packs, activeIdSet, preferredPacks) {
    const enabledPacks = [];
    const enableOverrides = [];
    const disableOverrides = [];
    packs.forEach((pk) => {
      const modIds = (pk.modules || []).map((m) => m.id);
      const anyActive = modIds.some((id) => activeIdSet.has(id));
      const isPackOn = preferredPacks ? preferredPacks.has(pk.slug) : anyActive;
      if (isPackOn) {
        enabledPacks.push(pk.slug);
        (pk.modules || []).forEach((m) => {
          const isOn = activeIdSet.has(m.id);
          if (m.default_enabled && !isOn) disableOverrides.push(m.id);
          if (!m.default_enabled && isOn) enableOverrides.push(m.id);
        });
      } else {
        (pk.modules || []).forEach((m) => {
          if (activeIdSet.has(m.id)) enableOverrides.push(m.id);
        });
      }
    });
    return { craft_packs: enabledPacks, craft_overrides: { enable: enableOverrides, disable: disableOverrides } };
  }

  async function saveCraftPackSettings(nextStyle, craft_packs, craft_overrides) {
    if (!state.scenario) return;
    const res = await callTool('ui_update_craft_modules', {
      scenario: state.scenario,
      style: nextStyle,
      craft_packs,
      craft_overrides,
    });
    if (res?.ok && state.data?.active?.overview) {
      const ov = state.data.active.overview;
      ov.style = res.style;
      ov.craft_packs = res.craft_packs;
      ov.craft_overrides = res.craft_overrides;
      ov.available_craft_packs = res.available_craft_packs;
      ov.craft_modules = res.craft_modules;
      if (res.available_styles) ov.available_styles = res.available_styles;
      renderDirector();
      showToast(`Craft updated (${res.craft_modules.length} active)`);
    }
  }

  async function saveFeatureSettings(opts) {
    if (!state.scenario) return;
    const res = await callTool('ui_update_features', { scenario: state.scenario, ...opts });
    if (res?.ok && state.data?.active?.overview) {
      state.data.active.overview.features = res.features;
      state.data.active.overview.preset = res.preset;
      if (res.oracle_preset) state.data.active.overview.oracle_preset = res.oracle_preset;
      if (res.oracle_config) state.data.active.overview.oracle_config = res.oracle_config;
      if (res.oracle_bundles) state.data.active.overview.oracle_bundles = res.oracle_bundles;
      if ('lifesim_config' in res) state.data.active.overview.lifesim_config = res.lifesim_config;
      if ('needs' in res) state.data.active.needs = res.needs || undefined;
      if ('economy' in res) state.data.active.economy = res.economy || undefined;
      if ('sim' in res) state.data.active.sim = res.sim || undefined;
      if (res.oracles) state.data.active.oracles = res.oracles;
      state.lastSnapshotKey = computeSnapshotKey(state.data);
      renderHeader();
      renderSceneBanner();
      renderMap();
      renderDirector();
      renderSettings();
      renderOracles();
      let msg;
      if (opts.lifesim_config) {
        const mods = res.lifesim_config?.modules || {};
        const onCnt = Object.values(mods).filter(Boolean).length;
        msg = `Life-Sim sub-modules updated (${onCnt}/${Object.keys(mods).length || 5} active)`;
      } else if (opts.oracle_bundles) {
        msg = `Elements bundles updated (${res.oracle_bundles?.length ?? 0} active)`;
      } else if (opts.oracle_preset || opts.oracle_config) {
        msg = `Oracle mode: ${res.oracle_preset || 'custom'}`;
      } else {
        msg = `Modules updated (${res.features.length} active)`;
      }
      showToast(msg);
    }
  }

  function renderDirector() {
    const active = state.data?.active;
    if (!active) return;
    const ov = active.overview || {};
    const feats = getActiveFeatures(ov);
    if (document.activeElement !== $('anInput')) {
      $('anInput').value = ov.authors_note || '';
    }

    // Conditional card visibility inside Director drawer
    $('cardCraftPacks').style.display = feats.has('craft') ? '' : 'none';
    $('cardDigests').style.display = feats.has('continuity') ? '' : 'none';
    $('cardBackdrops').style.display = feats.has('backdrops') ? '' : 'none';
    $('cardClueLedger').style.display = feats.has('continuity') ? '' : 'none';

    // Style & Collapsible Craft Packs
    const styles = ov.available_styles || ['slice-of-life-default', 'cozy-dialogue', 'cinematic-third'];
    const curStyle = ov.style || 'slice-of-life-default';
    $('craftStyleSelect').innerHTML = styles.map((s) => `<option value="${esc(s)}" ${s === curStyle ? 'selected' : ''}>${esc(s)}</option>`).join('');

    const packs = Array.isArray(ov.available_craft_packs) ? ov.available_craft_packs : [];
    const activeModIds = new Set(Array.isArray(ov.craft_modules) ? ov.craft_modules : []);
    const activePackSet = new Set(Array.isArray(ov.craft_packs) ? ov.craft_packs : packs.filter((p) => p.enabled).map((p) => p.slug));

    $('craftPacksList').innerHTML = packs.length
      ? packs.map((pk) => {
          const isOpen = openPackSlugs.has(pk.slug);
          const isOn = pk.active_count > 0;
          const chips = (pk.modules || []).map((m) => `
            <button class="craft-chip ${activeModIds.has(m.id) ? 'on' : ''}" data-mod-id="${esc(m.id)}" data-pack="${esc(pk.slug)}" title="${esc(m.description || m.id)}">
              <span>${activeModIds.has(m.id) ? '✓' : '○'}</span><span>${esc(m.label || m.name)}</span>
            </button>`).join('');
          return `
            <details class="pack-card" data-pack="${esc(pk.slug)}" ${isOpen ? 'open' : ''}>
              <summary class="pack-summary">
                <button type="button" class="pack-toggle ${isOn ? 'on' : ''}" data-toggle-pack="${esc(pk.slug)}" title="Toggle ${esc(pk.name)}">${isOn ? '✓' : ''}</button>
                <span class="pack-name">${esc(pk.name)}</span>
                <span class="pack-kind ${pk.kind === 'base' ? 'base' : ''}">${esc(pk.kind || 'base')}</span>
                <span class="pack-count">${pk.active_count}/${pk.total_count}</span>
              </summary>
              <div class="pack-body">
                ${pk.description ? `<div class="pack-desc">${esc(pk.description)}</div>` : ''}
                <div class="craft-chips">${chips}</div>
              </div>
            </details>`;
        }).join('')
      : '<div style="font-size:11.5px;color:var(--muted);">No craft packs found in _styles/packs/.</div>';

    $('craftPacksList').querySelectorAll('details.pack-card').forEach((det) => {
      det.addEventListener('toggle', () => {
        if (det.open) openPackSlugs.add(det.dataset.pack); else openPackSlugs.delete(det.dataset.pack);
      });
    });

    $('craftPacksList').querySelectorAll('.pack-toggle').forEach((btn) => {
      btn.addEventListener('click', (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        const slug = btn.dataset.togglePack;
        const pk = packs.find((p) => p.slug === slug);
        if (!pk) return;
        const nextIds = new Set(activeModIds);
        const nextPacks = new Set(activePackSet);
        const turningOn = pk.active_count === 0;
        let nextStyle = curStyle;

        if (turningOn) {
          if (pk.kind === 'base') {
            // Base packs swap cleanly: disable other base packs' modules
            packs.forEach((other) => {
              if (other.kind === 'base' && other.slug !== slug) {
                nextPacks.delete(other.slug);
                (other.modules || []).forEach((m) => nextIds.delete(m.id));
              }
            });
            if (pk.default_style && styles.includes(pk.default_style)) nextStyle = pk.default_style;
          }
          nextPacks.add(slug);
          (pk.modules || []).forEach((m) => { if (m.default_enabled) nextIds.add(m.id); });
        } else {
          nextPacks.delete(slug);
          (pk.modules || []).forEach((m) => nextIds.delete(m.id));
        }
        const payload = computePackPayloadFromActiveIds(packs, nextIds, nextPacks);
        saveCraftPackSettings(nextStyle, payload.craft_packs, payload.craft_overrides);
      });
    });

    $('craftPacksList').querySelectorAll('.craft-chip').forEach((btn) => {
      btn.addEventListener('click', () => {
        const modId = btn.dataset.modId;
        const packSlug = btn.dataset.pack;
        const nextIds = new Set(activeModIds);
        const nextPacks = new Set(activePackSet);
        if (nextIds.has(modId)) nextIds.delete(modId); else nextIds.add(modId);
        const pk = packs.find((p) => p.slug === packSlug);
        if (pk) {
          const anyLeft = (pk.modules || []).some((m) => nextIds.has(m.id));
          if (anyLeft) nextPacks.add(packSlug); else nextPacks.delete(packSlug);
        }
        const payload = computePackPayloadFromActiveIds(packs, nextIds, nextPacks);
        saveCraftPackSettings(curStyle, payload.craft_packs, payload.craft_overrides);
      });
    });

    // Live Scene Anchor editor
    const st = ov.state || {};
    const anchors = Array.isArray(st.scene_anchor) ? st.scene_anchor : [];
    $('anchorEditorList').innerHTML = anchors.length
      ? anchors.map((a, idx) => `
          <div class="anchor-item">
            <span>${esc(a)}</span>
            <button class="act-btn danger anchor-del" data-idx="${idx}" title="Remove">×</button>
          </div>`).join('')
      : '<div style="font-size:11.5px;color:var(--muted);">No mid-scene anchors pinned yet.</div>';
    $('anchorEditorList').querySelectorAll('.anchor-del').forEach((b) => {
      b.addEventListener('click', async () => {
        const next = anchors.filter((_, i) => i !== Number(b.dataset.idx));
        const res = await callTool('ui_update_memory', { scenario: state.scenario, scene_anchor: next });
        if (res?.state) { state.data.active.overview.state = res.state; renderHeader(); renderDirector(); showToast('Removed anchor'); }
      });
    });

    // Live Scene Digests editor
    const digests = Array.isArray(st.scene_digests) ? st.scene_digests : [];
    $('digestsEditorList').innerHTML = digests.length
      ? digests.map((d, idx) => `
          <details class="scene-break-card" style="margin:0;">
            <summary>
              <span>Scene ${esc(d.scene)}: ${esc(d.title || 'Untitled')}</span>
              <span style="color:var(--muted);font-weight:400;">#${esc(d.start_turn)}–${esc(d.end_turn)}</span>
            </summary>
            <div style="margin-top:6px;display:flex;flex-direction:column;gap:5px;">
              <textarea class="input-text digest-area" data-idx="${idx}" rows="5">${esc(d.summary || '')}</textarea>
              <div class="dock-row" style="justify-content:flex-end;">
                <button class="btn btn-xs btn-danger digest-del" data-idx="${idx}">Delete</button>
                <button class="btn btn-xs btn-primary digest-save" data-idx="${idx}">Save Digest</button>
              </div>
            </div>
          </details>`).join('')
      : '<div style="font-size:11.5px;color:var(--muted);">No condensed scenes yet—use Scene Break to create one.</div>';

    $('digestsEditorList').querySelectorAll('.digest-save').forEach((b) => {
      b.addEventListener('click', async () => {
        const idx = Number(b.dataset.idx);
        const area = $('digestsEditorList').querySelector(`.digest-area[data-idx="${idx}"]`);
        const next = digests.map((d, i) => (i === idx ? { ...d, summary: area.value } : d));
        const res = await callTool('ui_update_memory', { scenario: state.scenario, scene_digests: next });
        if (res?.state) { state.data.active.overview.state = res.state; renderStory(false); renderDirector(); showToast('Saved scene digest'); }
      });
    });
    $('digestsEditorList').querySelectorAll('.digest-del').forEach((b) => {
      b.addEventListener('click', async () => {
        const idx = Number(b.dataset.idx);
        const next = digests.filter((_, i) => i !== idx);
        const res = await callTool('ui_update_memory', { scenario: state.scenario, scene_digests: next });
        if (res?.state) { state.data.active.overview.state = res.state; renderStory(false); renderDirector(); showToast('Deleted scene digest'); }
      });
    });

    const memBadge = $('sceneMemoryBadge');
    if (memBadge) {
      const totalMem = anchors.length + digests.length;
      memBadge.textContent = totalMem > 0 ? `${anchors.length} pin · ${digests.length} digest` : 'Clean';
    }

    // Location Backdrops info
    const bd = active.backdrop_info || {};
    const allBd = Array.isArray(bd.all_backdrops) ? bd.all_backdrops : [];
    $('btnDirGenBackdrop').style.display = state.canSendMessage ? '' : 'none';
    const bdSummary = bd.available
      ? `Active: <strong>${esc(bd.file)}</strong> · Cached in vault: ${allBd.length} file(s).`
      : `No backdrop cached yet for <em>${esc(bd.location || 'current location')}</em> (suggested: <code>${esc(bd.suggested_slug || 'scene')}.png</code>).`;
    const bdChips = allBd.length
      ? `<div class="backdrop-chip-row">${allBd.map((f) => `<button class="cast-pill dir-bd-open" data-file="${esc(f)}" title="Open full backdrop">🖼 ${esc(f)}</button>`).join('')}</div>`
      : '';
    $('backdropMeta').innerHTML = bdSummary + bdChips;
    $('backdropMeta').querySelectorAll('.dir-bd-open').forEach((btn) => {
      btn.addEventListener('click', () => openLightbox(`backdrop:${btn.dataset.file}`));
    });

    // Cold Clue Ledger (Debug / Audit / Delete)
    const ledger = active.clue_ledger || {};
    const flatBuckets = [];
    Object.entries(ledger).forEach(([npcSlug, buckets]) => {
      (buckets || []).forEach((b) => flatBuckets.push({ npcSlug, ...b }));
    });
    const coldCount = flatBuckets.filter((b) => (b.status || 'cold') === 'cold').length;
    $('clueLedgerCount').textContent = `${coldCount} cold`;
    const listEl = $('clueLedgerList');
    if (!flatBuckets.length) {
      listEl.innerHTML = '<div style="font-size:11.5px;color:var(--muted);">No background clues recorded yet.</div>';
    } else {
      listEl.innerHTML = flatBuckets.map((b) => {
        const score = Number(b.score ?? (b.clues || []).reduce((acc, c) => acc + Number(c.weight || 1), 0));
        const thr = Math.max(1, Number(b.threshold || 3));
        const pct = Math.min(100, Math.round((score / thr) * 100));
        const isPromoted = b.status === 'promoted';
        const cluesHtml = (b.clues || []).map((c, ci) => `
          <div class="anchor-item" style="margin-top:4px;">
            <span><strong>${esc(c.date || '')}</strong> <span style="color:var(--accent);">(+${esc(c.weight || 1)})</span> ${esc(c.detail || '')}</span>
            <button class="act-btn danger clue-item-del" data-npc="${esc(b.npcSlug)}" data-bucket="${esc(b.bucket)}" data-ci="${ci}" title="Remove this clue">×</button>
          </div>`).join('');
        return `
          <div class="card" style="background:var(--surface-1);padding:8px 9px;gap:5px;">
            <div class="card-title" style="font-size:11.5px;">
              <span>${esc(b.npcSlug)} · <code>${esc(b.bucket)}</code></span>
              <span class="chip ${isPromoted ? 'chip-accent' : ''}">${isPromoted ? 'Promoted' : `${score}/${thr}`}</span>
            </div>
            ${b.note ? `<div style="font-size:10.5px;color:var(--muted);">${esc(b.note)}</div>` : ''}
            <div style="display:flex;align-items:center;gap:6px;">
              <div class="meter-bar"><div class="meter-fill" style="width:${pct}%"></div></div>
              <span style="font-size:10.5px;color:var(--muted);">Thr</span>
              <button class="chaos-btn clue-thr" data-npc="${esc(b.npcSlug)}" data-bucket="${esc(b.bucket)}" data-thr="${Math.max(1, thr - 1)}">−</button>
              <strong style="font-size:11px;min-width:12px;text-align:center;">${thr}</strong>
              <button class="chaos-btn clue-thr" data-npc="${esc(b.npcSlug)}" data-bucket="${esc(b.bucket)}" data-thr="${Math.min(12, thr + 1)}">+</button>
              <button class="btn btn-xs btn-danger clue-bucket-del" data-npc="${esc(b.npcSlug)}" data-bucket="${esc(b.bucket)}" title="Delete entire bucket">Del</button>
            </div>
            <div>${cluesHtml}</div>
          </div>`;
      }).join('');

      listEl.querySelectorAll('.clue-item-del').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const res = await callTool('ui_update_clue_ledger', {
            scenario: state.scenario,
            action: 'remove_clue',
            slug: btn.dataset.npc,
            bucket: btn.dataset.bucket,
            clue_index: Number(btn.dataset.ci),
          });
          if (res?.ok) { state.data.active.clue_ledger = res.ledger; renderDirector(); showToast('Removed clue'); }
        });
      });
      listEl.querySelectorAll('.clue-bucket-del').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const res = await callTool('ui_update_clue_ledger', {
            scenario: state.scenario,
            action: 'delete',
            slug: btn.dataset.npc,
            bucket: btn.dataset.bucket,
          });
          if (res?.ok) { state.data.active.clue_ledger = res.ledger; renderDirector(); showToast('Deleted clue bucket'); }
        });
      });
      listEl.querySelectorAll('.clue-thr').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const res = await callTool('ui_update_clue_ledger', {
            scenario: state.scenario,
            action: 'set_threshold',
            slug: btn.dataset.npc,
            bucket: btn.dataset.bucket,
            threshold: Number(btn.dataset.thr),
          });
          if (res?.ok) { state.data.active.clue_ledger = res.ledger; renderDirector(); showToast(`Threshold → ${btn.dataset.thr}`); }
        });
      });
    }
  }

  // --- Drawer 5: Settings (Chat Link, Cast Dialogue Colors, Scenario Modules, Add-Ons, Vault & Diagnostics) ---
  function renderSettings() {
    const active = state.data?.active;
    const ov = active?.overview || {};
    const feats = getActiveFeatures(ov);
    const scenarios = state.data?.scenarios || [];
    const activeScenObj = scenarios.find((s) => s.slug === state.scenario);
    const activeTitle = activeScenObj?.title || state.scenario || 'Story';

    // 1. Chat & Story Link
    const chkAutoRename = $('chkAutoRenameChat');
    if (chkAutoRename) {
      chkAutoRename.checked = Boolean(state.autoRenameChat);
    }
    const bindBadge = $('chatBindStatusBadge');
    const bindText = $('chatBindStatusText');
    const bindActions = $('chatBindActionsRow');
    const btnBind = $('btnSettingsBindChat');
    const btnNewChat = $('btnNewStoryChat');
    const boundHere = isCurrentChatBound();
    const assignedCnt = Number(state.data?.chat_prefs?.assigned_chat_count || 0);
    if (bindBadge && bindText) {
      if (!state.canSendMessage) {
        bindBadge.textContent = assignedCnt > 0 ? `${assignedCnt} linked` : 'Global view';
        bindBadge.className = assignedCnt > 0 ? 'chip chip-accent' : 'chip';
        bindText.textContent = 'Open Tavern-Lite inside a conversation Side Pane to assign that chat directly to this story.';
        if (bindActions) bindActions.style.display = 'none';
      } else if (!state.scenario) {
        bindBadge.textContent = 'No story';
        bindBadge.className = 'chip';
        bindText.textContent = 'Create or select a scenario first.';
        if (bindActions) bindActions.style.display = 'none';
      } else if (boundHere) {
        bindBadge.textContent = '✓ Assigned to Chat';
        bindBadge.className = 'chip chip-accent';
        bindText.innerHTML = `Opening this chat automatically loads <strong>${esc(activeTitle)}</strong> in the Side Pane.`;
        if (bindActions) bindActions.style.display = 'flex';
        if (btnBind) btnBind.textContent = state.autoRenameChat ? '↻ Sync & Rename Chat' : '↻ Re-Sync Chat Link';
        if (btnNewChat) btnNewChat.style.display = '';
      } else {
        bindBadge.textContent = state.pinnedToolScenario ? `Pinned: ${state.pinnedToolScenario}` : 'Not pinned';
        bindBadge.className = 'chip';
        bindText.innerHTML = state.pinnedToolScenario
          ? `This chat is currently pinned to <code>${esc(state.pinnedToolScenario)}</code>. Click below to reassign it to <strong>${esc(activeTitle)}</strong>.`
          : `Assign this chat to <strong>${esc(activeTitle)}</strong> so reopening this chat always switches straight to this story${state.autoRenameChat ? ' and renames the chat' : ''}.`;
        if (bindActions) bindActions.style.display = 'flex';
        if (btnBind) btnBind.textContent = `📌 Assign Chat to "${activeTitle}"`;
        if (btnNewChat) btnNewChat.style.display = '';
      }
    }

    // 2. Character Chat Colors (Theme-aware swatches + live sample + custom hex picker)
    const castColorsCard = $('cardCastColors');
    const castColorsList = $('castColorsList');
    const castColorsCount = $('castColorsCount');
    if (castColorsCard && castColorsList) {
      castColorsCard.style.display = active ? '' : 'none';
      if (active) {
        const mode = state.theme === 'light' ? 'light' : 'dark';
        const registry = buildCastRegistry(ov.cast || []);
        if (castColorsCount) {
          castColorsCount.textContent = `${registry.ordered.length} cast`;
        }
        if (!registry.ordered.length) {
          castColorsList.innerHTML = '<div style="font-size:11.5px;color:var(--muted);">No cast cards in this scenario yet. Add characters in the Lore drawer to customize dialogue colors.</div>';
        } else {
          castColorsList.innerHTML = registry.ordered.map((c) => {
            const hexVal = colorToHex(c.color);
            const activeTag = c._isAuto
              ? `Auto · ${c._paletteName || hexVal}`
              : (c._paletteName || c._rawColor || hexVal);
            const swatchesHtml = DIALOGUE_PALETTE.map((sw) => {
              const swHex = sw[mode];
              const isSelected = !c._isAuto && c._paletteName === sw.name;
              return `<button type="button" class="color-swatch-btn ${isSelected ? 'active' : ''}" data-slug="${esc(c.slug)}" data-name="${esc(c.name)}" data-color="${esc(sw.name)}" style="background-color:${swHex};" title="${esc(sw.name)} (${swHex})" aria-label="${esc(c.name)}: ${esc(sw.name)}"></button>`;
            }).join('');
            return `
              <div class="cast-color-row">
                <div class="cast-color-head">
                  <div class="cast-color-ident">
                    <span class="cast-color-dot-lg" style="background-color:${esc(c.color)};"></span>
                    <strong style="font-size:12px;">${esc(c.name)}</strong>
                    ${c.type === 'pc' ? '<span class="tag" style="font-size:9.5px;padding:0 5px;">PC</span>' : ''}
                    <span class="cast-color-sample" style="color:${esc(c.color)};">“Sample dialogue.”</span>
                  </div>
                  <div style="display:inline-flex;align-items:center;gap:5px;">
                    <span style="font-size:10.5px;color:var(--muted);">${esc(activeTag)}</span>
                    ${!c._isAuto ? `<button type="button" class="btn btn-xs btn-ghost cast-color-reset" data-slug="${esc(c.slug)}" data-name="${esc(c.name)}" title="Reset to automatic palette color">Auto</button>` : ''}
                  </div>
                </div>
                <div class="cast-color-controls">
                  ${swatchesHtml}
                  <input type="color" class="cast-hex-input" data-slug="${esc(c.slug)}" data-name="${esc(c.name)}" value="${esc(hexVal)}" title="Custom hex color for ${esc(c.name)}" aria-label="Custom hex color for ${esc(c.name)}" />
                </div>
              </div>`;
          }).join('');

          castColorsList.querySelectorAll('.color-swatch-btn').forEach((btn) => {
            btn.addEventListener('click', () => {
              setCastColor(btn.dataset.slug, btn.dataset.color, btn.dataset.name);
            });
          });
          castColorsList.querySelectorAll('.cast-color-reset').forEach((btn) => {
            btn.addEventListener('click', () => {
              setCastColor(btn.dataset.slug, 'auto', btn.dataset.name);
            });
          });
          castColorsList.querySelectorAll('.cast-hex-input').forEach((inp) => {
            inp.addEventListener('input', () => {
              state.colorOverrides[inp.dataset.slug] = inp.value;
              renderStory(false);
              const row = inp.closest('.cast-color-row');
              if (row) {
                const dot = row.querySelector('.cast-color-dot-lg');
                const sample = row.querySelector('.cast-color-sample');
                if (dot) dot.style.backgroundColor = inp.value;
                if (sample) sample.style.color = inp.value;
              }
            });
            inp.addEventListener('change', () => {
              setCastColor(inp.dataset.slug, inp.value, inp.dataset.name);
            });
          });
        }
      }
    }

    // 3. Scenario Feature Modules & Presets
    const scenModCard = $('cardScenarioModules');
    if (scenModCard) {
      scenModCard.style.display = active ? '' : 'none';
    }
    if (active && $('featurePresetsRow') && $('featureChips')) {
      const presets = ov.feature_presets || {
        barebones: { label: 'Barebones', features: ['craft'] },
        'living-world': { label: 'Living World', features: ['craft', 'continuity', 'backdrops'] },
        'solo-rpg': { label: 'Solo-RPG', features: ['craft', 'continuity', 'oracles', 'rpg', 'backdrops'] },
      };
      const curPreset = ov.preset || 'custom';
      $('featurePresetsRow').innerHTML = Object.entries(presets).map(([key, p]) => `
        <button class="preset-btn ${curPreset === key ? 'active' : ''}" data-preset="${esc(key)}" title="${esc(p.description || p.label)}">${esc(p.label)}</button>
      `).join('');
      $('featurePresetsRow').querySelectorAll('.preset-btn').forEach((btn) => {
        btn.addEventListener('click', () => saveFeatureSettings({ preset: btn.dataset.preset }));
      });

      const availFeats = ov.available_features || [
        { id: 'craft', label: 'Craft Packs', description: 'Modular style & craft packs' },
        { id: 'continuity', label: 'Deep Continuity', description: 'Clocks, calendar, digests, clue ledger, clerk' },
        { id: 'oracles', label: 'Oracles & Dice', description: 'Fate checks, Chaos Factor, oracle tables, dice' },
        { id: 'rpg', label: 'Rulesets & Sheets', description: 'Solo-RPG rulesets & character sheets' },
        { id: 'backdrops', label: 'Location Backdrops', description: 'Cached location banner art' },
      ];
      $('featureChips').innerHTML = availFeats.map((f) => `
        <button class="craft-chip ${feats.has(f.id) ? 'on' : ''}" data-feat="${esc(f.id)}" title="${esc(f.description || f.label)}">
          <span>${feats.has(f.id) ? '✓' : '○'}</span><span>${esc(f.label)}</span>
        </button>`).join('');
      $('featureChips').querySelectorAll('.craft-chip').forEach((btn) => {
        btn.addEventListener('click', () => {
          const next = new Set(feats);
          if (next.has(btn.dataset.feat)) next.delete(btn.dataset.feat); else next.add(btn.dataset.feat);
          saveFeatureSettings({ features: Array.from(next) });
        });
      });

      // Opt-in Life-Sim Sub-Toggles (only visible when `lifesim` feature is active)
      const lsWrap = $('lifesimSubWrap');
      if (lsWrap) {
        const hasLifeSim = feats.has('lifesim');
        lsWrap.style.display = hasLifeSim ? '' : 'none';
        if (hasLifeSim) {
          const availSub = ov.available_lifesim_toggles || [
            { id: 'map', label: 'World Map & Travel', description: 'Venue/room map, travel times, open hours & Map tab' },
            { id: 'schedules', label: 'NPC Schedules & Fog of War', description: 'Daily routines, overrides & presence' },
            { id: 'needs', label: 'Needs Meters', description: 'Coarse Energy, Mood & Hunger meters' },
            { id: 'economy', label: 'Economy & Shifts', description: 'Cash, calendar Rent/Bills & work shifts' },
            { id: 'phone', label: 'In-Game Phone', description: 'Phone drawer with Contacts, Bank/Bills, Calendar, Texts & Feed' },
          ];
          const curMods = { map: true, schedules: true, needs: true, economy: true, phone: true, ...(ov.lifesim_config?.modules || {}) };
          const onCount = availSub.filter((t) => !!curMods[t.id]).length;
          const cntEl = $('lifesimSubCount');
          if (cntEl) cntEl.textContent = `${onCount}/${availSub.length} active`;
          $('lifesimSubChips').innerHTML = availSub.map((t) => {
            const on = !!curMods[t.id];
            return `
              <button class="craft-chip ${on ? 'on' : ''}" data-ls-sub="${esc(t.id)}" title="${esc(t.description || t.label)}">
                <span>${on ? '✓' : '○'}</span><span>${esc(t.label)}</span>
              </button>`;
          }).join('');
          $('lifesimSubChips').querySelectorAll('.craft-chip').forEach((btn) => {
            btn.addEventListener('click', () => {
              const id = btn.dataset.lsSub;
              saveFeatureSettings({ lifesim_config: { ...curMods, [id]: !curMods[id] } });
            });
          });
        }
      }
    }

    // 4. Optional Add-Ons (dormant by default)
    const addons = Array.isArray(ov.addons) ? ov.addons : (Array.isArray(state.data?.addons) ? state.data.addons : []);
    const addonsBadge = $('addonsBadge');
    const addonsList = $('addonsList');
    if (addonsBadge && addonsList) {
      const enabledCount = addons.filter((a) => !!a.enabled).length;
      addonsBadge.textContent = `${enabledCount} enabled`;
      addonsBadge.className = enabledCount > 0 ? 'chip chip-accent' : 'chip';
      addonsList.innerHTML = addons.length
        ? addons.map((a) => `
            <div class="card" style="background:var(--surface-1);padding:8px 9px;gap:5px;">
              <div class="card-title" style="font-size:12px;">
                <span>${esc(a.label || a.id)}</span>
                <button type="button" class="btn btn-xs ${a.enabled ? '' : 'btn-primary'} addon-toggle-btn" data-addon="${esc(a.id)}" data-enable="${a.enabled ? '0' : '1'}">
                  ${a.enabled ? 'Disable' : 'Enable'}
                </button>
              </div>
              <div style="font-size:11px;color:var(--muted);line-height:1.4;">${esc(a.description || '')}</div>
              ${a.docs ? `<div style="font-size:10.5px;color:var(--muted);">Guide: <code>${esc(a.docs)}</code></div>` : ''}
            </div>`).join('')
        : '<div style="font-size:11.5px;color:var(--muted);">No optional add-ons available.</div>';
      addonsList.querySelectorAll('.addon-toggle-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const addonId = btn.dataset.addon;
          const nextOn = btn.dataset.enable === '1';
          const res = await callTool('ui_toggle_addon', { addon_id: addonId, enabled: nextOn, scenario: state.scenario });
          if (res?.ok) {
            state.data.addons = res.addons;
            if (state.data.active?.overview) {
              state.data.active.overview.addons = res.addons;
              if (res.available_features) state.data.active.overview.available_features = res.available_features;
              if (res.feature_presets) state.data.active.overview.feature_presets = res.feature_presets;
              if (res.available_lifesim_toggles) state.data.active.overview.available_lifesim_toggles = res.available_lifesim_toggles;
            }
            renderSettings();
            showToast(nextOn ? 'Add-on enabled (unlocked in Scenario Modules)' : 'Add-on hidden');
          }
        });
      });
    }

    // 5. Vault Storage & Optional Obsidian Folder
    const vInfo = state.data?.vault_info || {};
    const activeVault = vInfo.vault_path || state.data?.vault || '';
    const vSource = vInfo.source || 'default';
    if ($('vaultActivePath')) {
      $('vaultActivePath').textContent = activeVault || 'Built-in vault';
      $('vaultActivePath').title = activeVault;
    }
    if ($('vaultSourceBadge')) {
      const isCustom = vSource === 'config' || vSource === 'env' || vSource === 'cli';
      $('vaultSourceBadge').textContent = isCustom ? `Custom (${vSource})` : 'Built-in';
      $('vaultSourceBadge').className = isCustom ? 'chip chip-accent' : 'chip';
    }

    // 6. Diagnostics & Telemetry toggle + 1-Call Hook Monitor
    const chkTel = $('chkShowTelemetry');
    if (chkTel) {
      chkTel.checked = Boolean(state.showTelemetry);
    }
    const hm = active?.hook_monitor || {};
    const hmBadge = $('hookMonitorBadge');
    const hmStats = $('hookMonitorStats');
    const hmList = $('hookMonitorList');
    if (hmBadge && hmStats && hmList) {
      const hasErr = (hm.pre_errors || 0) > 0 || (hm.post_errors || 0) > 0;
      const hasDrift = (hm.redundant_read_warm || 0) > 0;
      if (!hm.total_events) {
        hmBadge.textContent = 'Waiting for turn';
        hmBadge.className = 'chip';
      } else if (hasErr) {
        hmBadge.textContent = `⚠ ${(hm.pre_errors || 0) + (hm.post_errors || 0)} err`;
        hmBadge.className = 'chip';
        hmBadge.style.color = '#f87171';
      } else if (hm.one_call_pct !== null && hm.one_call_pct !== undefined) {
        hmBadge.textContent = `${hm.one_call_pct}% 1-call${hm.avg_pre_ms != null ? ` · ${hm.avg_pre_ms}ms` : ''}`;
        hmBadge.className = hm.one_call_pct >= 80 && !hasDrift ? 'chip chip-accent' : 'chip';
        hmBadge.style.color = '';
      } else {
        hmBadge.textContent = `${hm.pre_injected || 0} pre-injected`;
        hmBadge.className = 'chip chip-accent';
        hmBadge.style.color = '';
      }

      const parts = [
        `Pre-injected: <strong>${hm.pre_injected || 0}</strong>`,
        `1-call: <strong>${hm.post_1call || 0}</strong>`,
        `2-call: <strong>${hm.post_2call || 0}</strong>`,
      ];
      if (hm.avg_pre_ms != null) parts.push(`Avg pre: <strong>${hm.avg_pre_ms}ms</strong>`);
      if (hasDrift) parts.push(`<span style="color:#f2b968;">Redundant read_warm: <strong>${hm.redundant_read_warm}</strong></span>`);
      if (hasErr) parts.push(`<span style="color:#f87171;">Errors: <strong>${(hm.pre_errors || 0) + (hm.post_errors || 0)}</strong></span>`);
      hmStats.innerHTML = parts.join(' · ') + (hm.log_path ? `<div style="margin-top:3px;opacity:0.75;">Log: <code>${esc(hm.log_path)}</code></div>` : '');

      const rec = Array.isArray(hm.recent) ? hm.recent : [];
      if (!rec.length) {
        hmList.innerHTML = '<div style="font-family:var(--sans);font-size:11.5px;color:var(--muted);">No hook events recorded yet for this scenario.</div>';
      } else {
        hmList.innerHTML = rec.map((ev) => {
          const ts = String(ev.ts || '').slice(11, 19);
          const hk = ev.hook === 'pre' ? 'PRE ' : 'POST';
          const turn = ev.turn_number != null ? `T${ev.turn_number}` : '--';
          const oc = String(ev.outcome || '');
          const ms = ev.latency_ms != null ? `${ev.latency_ms}ms` : '';
          const extras = [];
          if (ev.new_turns != null) extras.push(`${ev.new_turns}t`);
          if (ev.new_lore) extras.push(`+${ev.new_lore}lore`);
          if (Array.isArray(ev.flags) && ev.flags.length) extras.push(ev.flags.join(','));
          if (ev.redundant_read_warm) extras.push('REDUNDANT_READ');
          if (ev.error) extras.push(`ERR:${ev.error}`);
          const isBad = oc.includes('error') || ev.redundant_read_warm;
          const isGood = oc === 'injected' || oc === 'terminated_1call' || oc === 'terminated_2call_oracle';
          const color = isBad ? '#f87171' : (isGood ? '#34d399' : 'var(--muted)');
          return `<div class="anchor-item" style="padding:3px 6px;gap:6px;">
            <span style="color:var(--muted);">${esc(ts)}</span>
            <strong>${esc(hk)}</strong>
            <span>${esc(turn)}</span>
            <span style="color:${color};flex:1;">${esc(oc)}${extras.length ? ` (${esc(extras.join(' '))})` : ''}</span>
            <span style="color:var(--muted);">${esc(ms)}</span>
          </div>`;
        }).join('');
      }
    }
  }

  // --- Drawer 4: Oracles & Dice ---
  function formatEventSummary(ev) {
    if (!ev) return '';
    const tgt = ev.target?.name ? ` → ${ev.target.name}` : '';
    const m = ev.meaning ? ` · ${ev.meaning}` : '';
    const els = (ev.element_sparks || []).map((s) => `[${s.table}: ${s.roll}]`).join(' ');
    return `${ev.focus || 'Event'}${tgt}${m}${els ? ' ' + els : ''}`;
  }

  function formatAdjustmentSummary(adj) {
    if (!adj) return '';
    const base = (adj.adjustments || []).join(' + ');
    const els = (adj.element_sparks || []).map((s) => `[${s.table}: ${s.roll}]`).join(' ');
    if (els) return `${base} · ${els}`;
    return `${base}${adj.meaning_spark ? ' · ' + adj.meaning_spark : ''}`;
  }

  function formatRollSummary(r) {
    if (r.kind === 'fate') {
      const cfTxt = r.use_chaos_factor === false ? 'CF 5 (fixed)' : `CF ${r.chaos_factor}`;
      const evTxt = r.random_event ? ` · Event: ${formatEventSummary(r.random_event)}` : (r.random_event_triggered ? ' · RANDOM EVENT!' : '');
      return `Fate ("${r.question}") [${r.likelihood}, ${cfTxt}]: ${r.roll} → ${r.answer}${evTxt}`;
    }
    if (r.kind === 'scene') {
      let extra = r.guidance || '';
      if (r.scene_adjustment) {
        extra = formatAdjustmentSummary(r.scene_adjustment);
      } else if (r.random_event) {
        extra = formatEventSummary(r.random_event);
      }
      return `Scene Check [CF ${r.chaos_factor}]: ${r.roll} → ${r.outcome} (${extra})`;
    }
    if (r.kind === 'oracle') return `Oracle [${r.table}]: ${(r.rolls || []).join(' | ')}`;
    if (r.kind === 'check') return `Check [${r.label}]: ${r.total} → ${r.outcome}`;
    return `Dice [${r.expression}]: ${r.total}`;
  }

  function renderOracles() {
    const ov = state.data?.active?.overview || {};
    const ocfg = ov.oracle_config || {};
    const opreset = ov.oracle_preset || 'manual';
    const opresets = ov.oracle_presets || {
      manual: { label: 'Manual', description: 'Manual HUD & /oracle rolls only' },
      'one-page': { label: 'Light (One-Page)', description: 'Chaos fixed at 5, any doubles auto-chain Meaning' },
      mythic: { label: 'Full Emulator', description: 'Chaos Factor 1–9, auto scene checks & vault list events' },
    };
    const otoggles = ov.available_oracle_toggles || [];

    const badgeEl = $('oraclePresetBadge');
    if (badgeEl) badgeEl.textContent = opresets[opreset]?.label || 'Custom';
    const pRow = $('oraclePresetsRow');
    if (pRow) {
      pRow.innerHTML = Object.entries(opresets).map(([k, p]) => `
        <button class="preset-btn ${opreset === k ? 'active' : ''}" data-opreset="${esc(k)}" title="${esc(p.description || p.label)}">${esc(p.label)}</button>
      `).join('');
      pRow.querySelectorAll('.preset-btn').forEach((btn) => {
        btn.addEventListener('click', () => saveFeatureSettings({ oracle_preset: btn.dataset.opreset }));
      });
    }
    const tChips = $('oracleToggleChips');
    if (tChips && otoggles.length) {
      tChips.innerHTML = otoggles.map((t) => {
        const on = Boolean(ocfg[t.id]);
        return `<button class="craft-chip ${on ? 'on' : ''}" data-otoggle="${esc(t.id)}" title="${esc(t.description || t.label)}"><span>${on ? '✓' : '○'}</span><span>${esc(t.label)}</span></button>`;
      }).join('');
      tChips.querySelectorAll('.craft-chip').forEach((btn) => {
        btn.addEventListener('click', () => {
          const id = btn.dataset.otoggle;
          saveFeatureSettings({ oracle_config: { ...ocfg, [id]: !ocfg[id] } });
        });
      });
    }

    const obundles = new Set(ov.oracle_bundles || []);
    const availBundles = ov.available_oracle_bundles || [];
    const bChips = $('oracleBundleChips');
    if (bChips && availBundles.length) {
      bChips.innerHTML = availBundles.map((b) => {
        const on = obundles.has(b.id);
        return `<button class="craft-chip ${on ? 'on' : ''}" data-obundle="${esc(b.id)}" title="${esc(b.description || b.label)}"><span>${on ? '✓' : '○'}</span><span>${esc(b.label)}</span></button>`;
      }).join('');
      bChips.querySelectorAll('.craft-chip').forEach((btn) => {
        btn.addEventListener('click', () => {
          const next = new Set(obundles);
          if (next.has(btn.dataset.obundle)) next.delete(btn.dataset.obundle); else next.add(btn.dataset.obundle);
          saveFeatureSettings({ oracle_bundles: Array.from(next) });
        });
      });
    }

    const pendingBanner = $('pendingSceneBanner');
    const pendingSc = ov.state?.pending_scene_check;
    if (pendingBanner) {
      if (pendingSc) {
        pendingBanner.style.display = 'block';
        if (pendingSc.blind) {
          pendingBanner.innerHTML = `<div style="font-size:11.5px;"><strong>🔒 Blind Scene Check queued</strong> (Scene ${esc(pendingSc.for_scene || '?')}) — hidden until Turn 1 commits.</div>`;
        } else {
          let extra = esc(pendingSc.guidance || '');
          if (pendingSc.scene_adjustment) {
            extra = `<strong>${esc(formatAdjustmentSummary(pendingSc.scene_adjustment))}</strong>`;
          } else if (pendingSc.random_event) {
            extra = `<strong>${esc(formatEventSummary(pendingSc.random_event))}</strong>`;
          }
          pendingBanner.innerHTML = `<div style="font-size:11.5px;"><span class="roll-badge ${pendingSc.outcome === 'Interrupted' ? 'event' : ''}">Next Scene: ${esc(pendingSc.outcome)} (${pendingSc.roll})</span> <span style="margin-left:4px;">${extra}</span></div>`;
        }
      } else {
        pendingBanner.style.display = 'none';
      }
    }

    const tables = state.data?.active?.oracles || state.data?.global_oracles || [];
    const activeTableNames = new Set(tables.map((t) => String(t.table || '').toLowerCase()));
    const hasSolBundle = activeTableNames.has('everyday_hiccup');
    document.querySelectorAll('.quick-oracle[data-sol-only="1"]').forEach((btn) => {
      btn.style.display = hasSolBundle ? '' : 'none';
    });
    const sel = $('oracleTableSelect');
    const prev = sel.value;
    sel.innerHTML = tables.map((t) => `<option value="${esc(t.table)}" ${t.table === prev ? 'selected' : ''}>${esc(t.full_name)}</option>`).join('');

    const log = state.data?.active?.roll_log || state.localRolls;
    const el = $('rollLog');
    if (!log.length) {
      el.innerHTML = '<div class="empty" style="padding:14px;">Roll a Fate check, Oracle, or Dice to see results.</div>';
      return;
    }
    el.innerHTML = log.slice(0, 15).map((r, idx) => {
      let badge = '', detail = '';
      if (r.kind === 'fate') {
        const good = String(r.answer).includes('Yes');
        badge = `<span class="roll-badge ${good ? 'good' : ''}">${esc(r.answer)} (${r.roll})</span>` + (r.random_event_triggered ? ' <span class="roll-badge event">Random Event!</span>' : '');
        const cfLabel = r.use_chaos_factor === false ? 'CF 5' : `CF ${r.chaos_factor}`;
        const evHtml = r.random_event ? `<div style="margin-top:3px;font-size:11px;color:var(--accent);">↳ ${esc(formatEventSummary(r.random_event))}</div>` : '';
        detail = `<div>${esc(r.question)} <span style="color:var(--muted);">(${esc(r.likelihood)}, ${cfLabel})</span></div>${evHtml}`;
      } else if (r.kind === 'scene') {
        badge = `<span class="roll-badge ${r.outcome === 'Interrupted' ? 'event' : ''}">${esc(r.outcome)} (${r.roll})</span>` + (r.blind ? ' <span class="tag" style="font-size:10px;">Revealed</span>' : '');
        let extra = `<div style="color:var(--muted);">${esc(r.guidance)}</div>`;
        if (r.scene_adjustment) {
          extra = `<div style="font-weight:500;">${esc(formatAdjustmentSummary(r.scene_adjustment))}</div>`;
        } else if (r.random_event) {
          extra = `<div style="color:var(--accent);font-weight:500;">↳ ${esc(formatEventSummary(r.random_event))}</div>`;
        }
        detail = extra;
      } else if (r.kind === 'oracle') {
        badge = `<span class="roll-badge">${esc(r.table)}</span>`;
        detail = `<div style="font-weight:500;">${esc((r.rolls || []).join(' · '))}</div>`;
      } else if (r.kind === 'check') {
        badge = `<span class="roll-badge">${esc(r.outcome)} (${r.total})</span>`;
        detail = `<div>${esc(r.label)} · <span style="color:var(--muted);">${esc(r.formula)} (${r.raw_roll}) + ${r.stat_value + r.modifier}</span></div>`;
      } else {
        badge = `<span class="roll-badge">${esc(r.expression)} = ${r.total}</span>`;
      }
      return `
        <div class="roll-card">
          <div class="dock-row" style="justify-content:space-between;">
            <div>${badge}</div>
            <div style="display:flex;gap:4px;align-items:center;">
              <span style="font-size:10px;color:var(--muted);">${esc(r.ts || '')}</span>
              ${state.canUpdateContext ? `<button class="btn btn-xs pin-roll" data-idx="${idx}">Pin</button>` : ''}
            </div>
          </div>
          ${detail}
        </div>`;
    }).join('');
    el.querySelectorAll('.pin-roll').forEach((b) => {
      b.addEventListener('click', async () => {
        const r = log[Number(b.dataset.idx)];
        if (!r || !state.canUpdateContext) return;
        await app.updateModelContext({
          content: [{ type: 'text', text: `[Tavern-Lite Roll] ${formatRollSummary(r)}`, _meta: { 'com.google.antigravity/ui': { label: `Roll: ${r.kind}` } } }],
        });
        showToast('Pinned roll to next message');
      });
    });
  }

  async function sendChat(text) {
    if (!state.canSendMessage) return;
    await app.sendMessage({ role: 'user', content: [{ type: 'text', text }] });
  }

