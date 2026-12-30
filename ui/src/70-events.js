  // --- Event Bindings ---
  if ($('tabStory')) {
    $('tabStory').addEventListener('click', () => setTab('story'));
  }
  if ($('tabMap')) {
    $('tabMap').addEventListener('click', () => setTab(state.activeTab === 'map' ? 'story' : 'map'));
  }
  if ($('btnSceneMenu')) {
    $('btnSceneMenu').addEventListener('click', (e) => {
      e.stopPropagation();
      setHudPopover('scene');
    });
  }
  if ($('sceneMenuPopover')) {
    $('sceneMenuPopover').addEventListener('click', (e) => e.stopPropagation());
  }
  if ($('newScenarioPopover')) {
    $('newScenarioPopover').addEventListener('click', (e) => e.stopPropagation());
  }
  if ($('wsLoc')) {
    $('wsLoc').addEventListener('click', (e) => {
      e.stopPropagation();
      const active = state.data?.active;
      const ov = active?.overview || {};
      const feats = getActiveFeatures(ov);
      const hasMapTab = Boolean(
        active
        && feats.has('lifesim')
        && ov.lifesim_config?.modules?.map !== false
        && active.sim?.map?.enabled !== false
      );
      if (hasMapTab) {
        setTab('map');
      } else if (feats.has('backdrops') && active?.backdrop_info?.available && active?.backdrop_info?.file) {
        openLightbox(`backdrop:${active.backdrop_info.file}`);
      }
    });
  }
  document.addEventListener('click', () => {
    if (state.openHudPopover) closeHudPopovers();
    if (state.mapMenuOpen) { state.mapMenuOpen = false; renderMap(); }
  });
  document.querySelectorAll('.nav-pill').forEach((b) => b.addEventListener('click', () => { closeHudPopovers(); toggleDrawer(b.dataset.drawer); }));
  document.querySelectorAll('.drawer-close').forEach((b) => b.addEventListener('click', () => setDrawer(null)));
  $('drawerScrim').addEventListener('click', () => setDrawer(null));
  document.addEventListener('keydown', (e) => {
    if (state.lightbox) {
      if (e.key === 'Escape') { closeLightbox(); return; }
      if (e.key === 'ArrowLeft') { stepLightbox(-1); return; }
      if (e.key === 'ArrowRight') { stepLightbox(1); return; }
    }
    if (e.key === 'Escape') {
      if (state.openHudPopover) { closeHudPopovers(); return; }
      if (state.phoneOpen) { setPhoneOpen(false); return; }
      if (state.mapQuickAdd) { state.mapQuickAdd = null; renderMap(); return; }
      if (state.mapMenuOpen) { state.mapMenuOpen = false; renderMap(); return; }
      if (state.mapListOpen) { state.mapListOpen = false; renderMap(); return; }
      if ($('entryOverlay').classList.contains('open')) closeEntryOverlay();
      else if (state.openDrawer) setDrawer(null);
      else if (state.editingTurnIndex !== null) { state.editingTurnIndex = null; renderStory(false); }
    }
  });

  $('scenarioSelect').addEventListener('change', () => {
    state.scenario = $('scenarioSelect').value || null;
    state.sessionFile = null;
    state.searchResults = null;
    state.gmReveal = false;
    state.pendingForceTravel = null;
    state.selectedMapVenueId = null;
    state.selectedMapRoomId = null;
    state.mapView = 'city';
    state.activeLocalVenueId = null;
    state.mapEditPins = false;
    state.mapQuickAdd = null;
    state.mapListOpen = false;
    state.mapMenuOpen = false;
    state.mapCameras = {};
    closeHudPopovers();
    state.phoneContactQuery = '';
    state.phoneActiveThreadSlug = null;
    state.phoneNewTextPickerOpen = false;
    state.phoneTextDrafts = {};
    setPhoneOpen(false);
    setTab('story');
    $('loreSearch').value = '';
    refreshDashboard({ scenario: state.scenario, sessionFile: null, setActive: true });
  });

  async function bindCurrentChatToStory() {
    if (!state.scenario) return showToast('Select a story first');
    const scenarios = state.data?.scenarios || [];
    const title = scenarios.find((s) => s.slug === state.scenario)?.title || state.scenario;
    const res = await callTool('ui_bind_chat', {
      scenario: state.scenario,
      rename_chat: Boolean(state.autoRenameChat),
    });
    if (res?.chat_prefs && state.data) {
      state.data.chat_prefs = res.chat_prefs;
    }
    state.pinnedToolScenario = state.scenario;
    renderHeader();
    renderSettings();
    if (state.canSendMessage) {
      await sendChat(`[HUD] [BIND_STORY:${state.scenario}]`);
      showToast(state.autoRenameChat ? `Assigning & renaming chat to "${title}"…` : `Assigning chat to "${title}"…`);
    } else {
      showToast(`Set "${title}" as active story`);
    }
  }
  if ($('btnBindChat')) {
    $('btnBindChat').addEventListener('click', bindCurrentChatToStory);
  }
  if ($('btnSettingsBindChat')) {
    $('btnSettingsBindChat').addEventListener('click', bindCurrentChatToStory);
  }
  if ($('btnNewStoryChat')) {
    $('btnNewStoryChat').addEventListener('click', async () => {
      if (!state.scenario || !state.canSendMessage) return;
      const scenarios = state.data?.scenarios || [];
      const title = scenarios.find((s) => s.slug === state.scenario)?.title || state.scenario;
      try {
        await app.sendMessage({
          role: 'user',
          content: [{ type: 'text', text: `[HUD] [BIND_STORY:${state.scenario}]` }],
          _meta: { 'com.google.antigravity/message': { target: 'new' } },
        });
        showToast(`Started new dedicated chat for "${title}"`);
      } catch (err) {
        showToast(err?.message || 'Could not start new chat');
      }
    });
  }
  if ($('chkAutoRenameChat')) {
    $('chkAutoRenameChat').addEventListener('change', async (ev) => {
      state.autoRenameChat = Boolean(ev.target.checked);
      const res = await callTool('ui_update_chat_preferences', {
        auto_rename_chat: state.autoRenameChat,
        active_scenario: state.scenario,
      });
      if (res?.chat_prefs && state.data) {
        state.data.chat_prefs = res.chat_prefs;
      }
      renderSettings();
      showToast(state.autoRenameChat ? 'Auto-rename chat ON' : 'Auto-rename chat OFF');
    });
  }
  if ($('btnEditScenarioMd')) {
    $('btnEditScenarioMd').addEventListener('click', async () => {
      if (!state.scenario) return;
      setDrawer('lore');
      await openEntryOverlay('scenario.md');
      if (!state.drawerEditing && $('btnToggleEditEntry')) $('btnToggleEditEntry').click();
    });
  }
  $('sessionSelect').addEventListener('change', () => {
    state.sessionFile = $('sessionSelect').value || null;
    closeHudPopovers();
    refreshDashboard({ sessionFile: state.sessionFile });
  });
  $('btnRefresh').addEventListener('click', () => refreshDashboard().then(() => showToast('Refreshed vault')));
  $('btnNewScenario').addEventListener('click', (e) => {
    e.stopPropagation();
    setHudPopover('newScenario');
    if (state.openHudPopover === 'newScenario' && $('newScenTitle')) $('newScenTitle').focus();
  });
  if ($('btnGuidedNewScen')) {
    $('btnGuidedNewScen').addEventListener('click', () => {
      closeHudPopovers();
      sendChat('/new-scenario');
    });
  }
  if ($('btnCreateScenQuick')) {
    $('btnCreateScenQuick').addEventListener('click', async () => {
      const title = $('newScenTitle')?.value.trim();
      if (!title) return showToast('Enter a scenario title');
      const premise = $('newScenPremise')?.value.trim() || '';
      const preset = $('newScenPreset')?.value || 'barebones';
      const res = await callTool('ui_create_scenario', { title, premise, preset });
      if (res?.ok && res?.dashboard) {
        $('newScenTitle').value = '';
        if ($('newScenPremise')) $('newScenPremise').value = '';
        closeHudPopovers();
        state.scenario = res.slug;
        state.sessionFile = null;
        applyDashboard(res.dashboard);
        showToast(`Created scenario: ${title}`);
      }
    });
  }
  $('btnStartSession').addEventListener('click', async () => {
    closeHudPopovers();
    if (!state.scenario) return showToast('Create or select a scenario first');
    if (state.canSendMessage) {
      markAwaitingNarrator();
      sendChat(`/start-session ${state.scenario} [HUD]`);
    } else {
      const res = await callTool('ui_create_session', { scenario: state.scenario, title: 'Session' });
      if (res?.dashboard) { applyDashboard(res.dashboard); showToast('Started new blank session'); }
    }
  });
  $('btnOpenDoc').addEventListener('click', async () => {
    closeHudPopovers();
    const abs = state.data?.active?.current_session_abs;
    if (!abs) return showToast('No active session file');
    try {
      await app.request({ method: 'com.google.antigravity/toggle-aux-pane', params: { tabType: 'fileView', uri: `file://${abs}` } });
    } catch { showToast('File open unavailable here'); }
  });

  $('btnExpandBackdrop').addEventListener('click', (e) => {
    e.stopPropagation();
    closeHudPopovers();
    const file = state.data?.active?.backdrop_info?.file;
    if (file) openLightbox(`backdrop:${file}`);
  });
  $('sceneBanner').addEventListener('click', (e) => {
    if (e.target.closest('button, select, input, .chaos-ctl, .solid-popover, .hud-status-chip')) return;
    const bd = state.data?.active?.backdrop_info;
    if (bd?.available && bd?.file && !state.backdropHidden) {
      openLightbox(`backdrop:${bd.file}`);
    }
  });
  $('btnToggleBackdrop').addEventListener('click', () => {
    state.backdropHidden = !state.backdropHidden;
    closeHudPopovers();
    renderSceneBanner();
  });
  const requestBackdrop = async (overrideLoc = null, overrideSlug = null) => {
    const active = state.data?.active;
    if (!active || !state.canSendMessage) return;
    closeHudPopovers();
    const bd = active.backdrop_info || {};
    const loc = overrideLoc || bd.location || 'current location';
    const sugSlug = overrideSlug || bd.suggested_slug || 'scene';
    await sendChat(`[HUD] Generate and cache a reusable location backdrop for scenario \`${active.slug}\` at location "${loc}" (save to \`assets/backdrops/${sugSlug}.png\`) and refresh the HUD.`);
    showToast('Requested backdrop generation');
  };
  const requestPortrait = async (castSlug, castName) => {
    const active = state.data?.active;
    if (!active || !state.canSendMessage || !castSlug) return;
    await sendChat(`[HUD] Generate and cache a character portrait for scenario \`${active.slug}\`, character "${castName || castSlug}" (slug \`${castSlug}\`, save to \`assets/portraits/${castSlug}.png\`) matching their cast card appearance and the scenario's visual style, then refresh the HUD.`);
    showToast(`Requested portrait for ${castName || castSlug}`);
  };
  const requestTurnPovImage = async (turnIdx) => {
    const active = state.data?.active;
    if (!active || !state.canSendMessage || !turnIdx) return;
    const sessFile = active.current_session || 'session-01.md';
    const sessStem = sessFile.replace(/\.[^.]+$/, '');
    const nudge = consumeTransientNudge();
    const extra = nudge ? ` Visual note: ${nudge}` : '';
    await sendChat(`[HUD] [POV_SNAP:${active.slug}:${sessFile}:${turnIdx}] Generate a first-person PC POV 16:9 scene image for Turn #${turnIdx} of \`${sessFile}\` (save to \`assets/scenes/${sessStem}-t${turnIdx}.png\`) matching the exact contextual outfits, hairstyles, expressions, lighting, and setting in the scene.${extra}`);
    showToast(`Requested POV image for Turn #${turnIdx}`);
  };
  $('btnGenBackdrop').addEventListener('click', () => requestBackdrop());
  $('btnDirGenBackdrop').addEventListener('click', () => requestBackdrop());
  $('btnGenPortrait').addEventListener('click', () => {
    const entry = state.drawerEntry;
    const castSlug = getEntryCastSlug(entry);
    if (!castSlug) return;
    const name = entry?.frontmatter?.name || entry?.frontmatter?.title || castSlug;
    requestPortrait(castSlug, name);
  });
  $('lbClose').addEventListener('click', closeLightbox);
  $('lbPrev').addEventListener('click', (e) => { e.stopPropagation(); stepLightbox(-1); });
  $('lbNext').addEventListener('click', (e) => { e.stopPropagation(); stepLightbox(1); });
  $('lbStage').addEventListener('click', (e) => {
    if (e.target === $('lbStage')) closeLightbox();
  });
  $('lbRegen').addEventListener('click', async () => {
    const item = state.lightbox?.items?.[state.lightbox?.index];
    if (!item) return;
    closeLightbox();
    if (item.kind === 'backdrop') {
      await requestBackdrop(item.location, item.suggestedSlug);
    } else if (item.kind === 'portrait') {
      await requestPortrait(item.castSlug, item.castName);
    } else if (item.kind === 'turn_image') {
      await requestTurnPovImage(item.turnIndex);
    }
  });

  $('btnEditWorld').addEventListener('click', () => {
    closeHudPopovers();
    $('worldEditor').classList.toggle('open');
  });
  $('btnSaveWorld').addEventListener('click', async () => {
    if (!state.scenario) return;
    const res = await callTool('ui_update_world_state', {
      scenario: state.scenario,
      date: $('weDate').value.trim() || null,
      day_of_week: $('weDay').value.trim() || null,
      time: $('weTime').value.trim() || null,
      weather: $('weWeather').value.trim() || null,
      location: $('weLocation').value.trim() || null,
    });
    if (res?.state) {
      $('worldEditor').classList.remove('open');
      await refreshDashboard();
      showToast('Updated world state');
    }
  });

  async function nudgeChaos(delta) {
    if (!state.scenario) return;
    const cur = Number(state.data?.active?.overview?.state?.chaos_factor ?? 5);
    const next = Math.max(1, Math.min(9, cur + delta));
    const res = await callTool('ui_update_world_state', { scenario: state.scenario, chaos_factor: next });
    if (res?.state) { state.data.active.overview.state = res.state; renderSceneBanner(); }
  }
  $('btnChaosDown').addEventListener('click', () => nudgeChaos(-1));
  $('btnChaosUp').addEventListener('click', () => nudgeChaos(1));

  // Persistent Text-Message Mode toggle + Collapsible 1-turn OOC Direction Tray
  state.smsMode = false;
  const SMS_MODE_NUDGE = 'Text-Message Mode: format texts inside a fenced ```sms <Name> · <HH:MM>``` block (one message bubble per line; use [photo: ...] for image attachments). Skip the 2-4 paragraph rule during texting, never narrate repetitive typing-dot or phone-buzz choreography, vary bubble count/length naturally, and add at most one brief room line only if something physically changes.';
  function syncDirectBadge() {
    const activeChips = $('directorChips') ? $('directorChips').querySelectorAll('.dir-chip.active:not(.sms-toggle)').length : 0;
    const hasText = Boolean($('nudgeInput')?.value.trim());
    const count = activeChips + (hasText ? 1 : 0) + (state.smsMode ? 1 : 0);
    const badge = $('directCountBadge');
    const toggleBtn = $('btnToggleDirect');
    const tray = $('directTray');
    if (badge) {
      badge.textContent = String(count);
      badge.style.display = count > 0 ? '' : 'none';
    }
    if (toggleBtn) {
      toggleBtn.classList.toggle('active', Boolean(state.directOpen || count > 0));
    }
    if (tray) {
      tray.style.display = state.directOpen ? 'flex' : 'none';
    }
  }
  if ($('btnToggleDirect')) {
    $('btnToggleDirect').addEventListener('click', () => {
      state.directOpen = !state.directOpen;
      syncDirectBadge();
      if (state.directOpen && $('nudgeInput')) $('nudgeInput').focus();
    });
  }
  if ($('nudgeInput')) {
    $('nudgeInput').addEventListener('input', syncDirectBadge);
  }
  function syncSmsModeUi() {
    const btn = $('btnSmsMode');
    const inp = $('moveInput');
    if (btn) btn.classList.toggle('active', Boolean(state.smsMode));
    if (inp) {
      inp.classList.toggle('sms-active', Boolean(state.smsMode));
      inp.placeholder = state.smsMode
        ? 'Text message (one line per bubble, ⌘/Ctrl+Enter to send)...'
        : "Write your character's move (⌘/Ctrl+Enter to send)...";
    }
    syncDirectBadge();
  }
  if ($('btnSmsMode')) {
    $('btnSmsMode').addEventListener('click', () => {
      state.smsMode = !state.smsMode;
      syncSmsModeUi();
      showToast(state.smsMode ? 'Text-Message Mode ON' : 'Text-Message Mode OFF');
    });
  }
  $('directorChips').querySelectorAll('.dir-chip:not(.sms-toggle)').forEach((chip) => {
    chip.addEventListener('click', () => {
      chip.classList.toggle('active');
      syncDirectBadge();
    });
  });
  function consumeTransientNudge() {
    const parts = [];
    if (state.smsMode) parts.push(SMS_MODE_NUDGE);
    $('directorChips').querySelectorAll('.dir-chip.active:not(.sms-toggle)').forEach((chip) => {
      if (chip.dataset.nudge) parts.push(chip.dataset.nudge.trim());
      chip.classList.remove('active');
    });
    const text = $('nudgeInput').value.trim();
    if (text) parts.push(text);
    $('nudgeInput').value = '';
    if (!state.smsMode) state.directOpen = false;
    syncDirectBadge();
    return parts.join('; ');
  }

  // Composer Send (with Cmd/Ctrl+Enter)
  async function submitTurn() {
    if (!state.scenario || !state.canSendMessage) return;
    let move = $('moveInput').value.trim();
    if (state.smsMode && move && !/```(?:sms|imessage|text)/i.test(move)) {
      const castList = state.data?.active?.overview?.cast || [];
      const pc = castList.find((c) => c.type === 'pc');
      const pcName = (pc?.name || 'You').split(/\s+/)[0];
      const clkTime = state.data?.active?.overview?.state?.time || '';
      const hdr = clkTime ? `${pcName} · ${clkTime}` : pcName;
      move = `\`\`\`sms ${hdr}\n${move}\n\`\`\``;
    }
    const nudge = consumeTransientNudge();
    if (move && state.data?.active?.current_session) {
      await callTool('ui_save_player_turn', { scenario: state.scenario, content: move, session_file: state.sessionFile });
      $('moveInput').value = '';
      await refreshDashboard();
      markAwaitingNarrator();
      const msg = nudge ? `/turn (${state.scenario}) [HUD] [OOC: ${nudge}]` : `/turn (${state.scenario}) [HUD]`;
      await sendChat(msg);
      showToast('Turn sent');
    } else if (move) {
      $('moveInput').value = '';
      markAwaitingNarrator();
      const msg = nudge ? `/turn (${state.scenario}) [HUD] ${move}\n\n[OOC: ${nudge}]` : `/turn (${state.scenario}) [HUD] ${move}`;
      await sendChat(msg);
    } else {
      markAwaitingNarrator();
      const msg = nudge ? `/turn (${state.scenario}) [HUD] [OOC: ${nudge}]` : `/turn (${state.scenario}) [HUD]`;
      await sendChat(msg);
      showToast('Triggered /turn');
    }
  }
  $('btnSendTurn').addEventListener('click', submitTurn);
  $('moveInput').addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); submitTurn(); }
  });

  $('btnSwipe').addEventListener('click', async () => {
    if (!state.scenario || !state.canSendMessage) return;
    const nudge = consumeTransientNudge();
    markAwaitingNarrator();
    await sendChat(nudge ? `/swipe (${state.scenario}) [HUD] ${nudge}` : `/swipe (${state.scenario}) [HUD]`);
    showToast('Swiping last turn…');
  });
  $('btnEndScene').addEventListener('click', async () => {
    if (!state.scenario || !state.canSendMessage) return;
    const transition = $('nudgeInput').value.trim();
    $('nudgeInput').value = '';
    await sendChat(transition ? `/scene-break (${state.scenario}) [HUD] Next scene: ${transition}` : `/scene-break (${state.scenario}) [HUD]`);
    showToast('Condensing scene…');
  });
  $('btnEndSession').addEventListener('click', async () => {
    if (!state.scenario || !state.canSendMessage) return;
    closeHudPopovers();
    await sendChat(`/end-session ${state.scenario}`);
  });

  if ($('chkShowTelemetry')) {
    $('chkShowTelemetry').addEventListener('change', (ev) => {
      state.showTelemetry = Boolean(ev.target.checked);
      try { window.localStorage?.setItem('tavern.showTelemetry', state.showTelemetry ? '1' : '0'); } catch {}
      renderStory(false);
    });
  }

  // Director events
  $('btnSaveAN').addEventListener('click', async () => {
    if (!state.scenario) return;
    const res = await callTool('ui_save_authors_note', { scenario: state.scenario, content: $('anInput').value });
    if (res?.ok) { state.data.active.overview.authors_note = $('anInput').value; showToast("Saved Author's Note"); }
  });
  $('craftStyleSelect').addEventListener('change', () => {
    const ov = state.data?.active?.overview;
    if (!ov) return;
    const packs = Array.isArray(ov.available_craft_packs) ? ov.available_craft_packs : [];
    const activeIds = new Set(Array.isArray(ov.craft_modules) ? ov.craft_modules : []);
    const activePackSet = new Set(Array.isArray(ov.craft_packs) ? ov.craft_packs : packs.filter((p) => p.enabled).map((p) => p.slug));
    const payload = computePackPayloadFromActiveIds(packs, activeIds, activePackSet);
    saveCraftPackSettings($('craftStyleSelect').value, payload.craft_packs, payload.craft_overrides);
  });

  // Craft Pack Export / Import UI
  $('btnExportPack').addEventListener('click', async () => {
    if (!state.scenario) return;
    const res = await callTool('ui_export_craft_pack', { scenario: state.scenario, save_file: true });
    if (res?.ok) {
      $('packIoTitle').textContent = `Exported: ${res.slug}.tavernpack.json (${res.module_count} modules)`;
      $('packIoText').value = JSON.stringify(res.pack_json, null, 2);
      $('btnPackCopy').style.display = '';
      $('btnPackLoadFile').style.display = 'none';
      $('btnPackImportSubmit').style.display = 'none';
      $('packIoBox').classList.add('open');
      showToast(res.saved_path ? `Saved to _styles/exports/${res.slug}.tavernpack.json` : 'Pack exported');
    }
  });
  $('btnImportPackToggle').addEventListener('click', () => {
    $('packIoTitle').textContent = 'Import .tavernpack.json';
    $('packIoText').value = '';
    $('btnPackCopy').style.display = 'none';
    $('btnPackLoadFile').style.display = '';
    $('btnPackImportSubmit').style.display = '';
    $('packIoBox').classList.add('open');
  });
  $('btnPackIoClose').addEventListener('click', () => $('packIoBox').classList.remove('open'));
  $('btnPackCopy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('packIoText').value); showToast('Copied pack JSON'); }
    catch { $('packIoText').select(); document.execCommand('copy'); showToast('Copied pack JSON'); }
  });
  $('btnPackLoadFile').addEventListener('click', () => $('packFileInput').click());
  $('packFileInput').addEventListener('change', async (ev) => {
    const f = ev.target.files?.[0];
    if (!f) return;
    $('packIoText').value = await f.text();
    ev.target.value = '';
  });
  $('btnPackImportSubmit').addEventListener('click', async () => {
    const raw = $('packIoText').value.trim();
    if (!raw) return;
    const res = await callTool('ui_import_craft_pack', { pack_json: raw, overwrite: true, scenario: state.scenario });
    if (res?.ok) {
      if (state.data?.active?.overview && res.available_craft_packs) {
        state.data.active.overview.available_craft_packs = res.available_craft_packs;
        if (res.available_styles) state.data.active.overview.available_styles = res.available_styles;
      }
      $('packIoBox').classList.remove('open');
      renderDirector();
      showToast(`Imported pack: ${res.slug} (${(res.imported_modules || []).length} modules)`);
    }
  });
  $('btnAddAnchor').addEventListener('click', async () => {
    if (!state.scenario) return;
    const val = $('newAnchorInput').value.trim();
    if (!val) return;
    const cur = Array.isArray(state.data?.active?.overview?.state?.scene_anchor) ? state.data.active.overview.state.scene_anchor : [];
    const res = await callTool('ui_update_memory', { scenario: state.scenario, scene_anchor: [...cur, val] });
    if (res?.state) {
      state.data.active.overview.state = res.state;
      $('newAnchorInput').value = '';
      renderHeader();
      renderDirector();
      showToast('Pinned scene anchor');
    }
  });
  $('btnClearAnchors').addEventListener('click', async () => {
    if (!state.scenario) return;
    const res = await callTool('ui_update_memory', { scenario: state.scenario, scene_anchor: [] });
    if (res?.state) { state.data.active.overview.state = res.state; renderHeader(); renderDirector(); showToast('Cleared anchors'); }
  });

  // Lore drawer events
  $('loreFilters').querySelectorAll('.pill-btn').forEach((b) => {
    b.addEventListener('click', () => {
      state.loreCat = b.dataset.cat;
      $('loreFilters').querySelectorAll('.pill-btn').forEach((x) => x.classList.toggle('active', x === b));
      if (!$('loreSearch').value.trim()) { state.searchResults = null; renderLore(); }
    });
  });
  $('btnToggleSecrets').addEventListener('click', () => {
    state.showSecrets = !state.showSecrets;
    renderLore();
    showToast(state.showSecrets ? 'GM Secrets revealed' : 'GM Secrets hidden');
  });
  let searchTimer = null;
  $('loreSearch').addEventListener('input', () => {
    clearTimeout(searchTimer);
    const q = $('loreSearch').value.trim();
    if (!q) { state.searchResults = null; renderLore(); return; }
    searchTimer = setTimeout(async () => {
      if (!state.scenario) return;
      const res = await callTool('ui_search_vault', { scenario: state.scenario, query: q, scope: state.loreCat === 'all' ? 'all' : state.loreCat, include_gm_secrets: state.showSecrets });
      if (res) { state.searchResults = res.results || []; renderLore(); }
    }, 220);
  });
  $('btnCloseEntry').addEventListener('click', closeEntryOverlay);
  $('btnToggleEditEntry').addEventListener('click', () => {
    state.drawerEditing = !state.drawerEditing;
    $('entryPreview').style.display = state.drawerEditing ? 'none' : 'block';
    $('entryEditor').style.display = state.drawerEditing ? 'block' : 'none';
    $('btnSaveEntry').style.display = state.drawerEditing ? '' : 'none';
    $('btnToggleEditEntry').textContent = state.drawerEditing ? 'Preview' : 'Edit';
  });
  $('btnSaveEntry').addEventListener('click', async () => {
    if (!state.scenario || !state.drawerEntry) return;
    const res = await callTool('ui_save_entry', {
      scenario: state.scenario,
      rel_path: state.drawerEntry.rel_path,
      raw_markdown: $('entryEditor').value,
      preserve_hidden_secrets: !state.showSecrets,
    });
    if (res?.ok) {
      if (res.overview && state.data?.active) state.data.active.overview = res.overview;
      showToast('Saved entry');
      await openEntryOverlay(state.drawerEntry.rel_path);
      renderLore();
      renderHeader();
      renderSettings();
    }
  });
  if ($('btnOpenEntryFile')) {
    $('btnOpenEntryFile').addEventListener('click', async () => {
      const abs = state.drawerEntry?.abs_path;
      if (!abs) return showToast('File path unavailable');
      try {
        await app.request({ method: 'com.google.antigravity/toggle-aux-pane', params: { tabType: 'fileView', uri: `file://${abs}` } });
      } catch { showToast('Editor file tab unavailable here'); }
    });
  }
  if ($('btnDeleteEntry')) {
    $('btnDeleteEntry').addEventListener('click', () => {
      if ($('entryDeleteConfirm')) $('entryDeleteConfirm').style.display = 'flex';
    });
  }
  if ($('btnCancelDeleteEntry')) {
    $('btnCancelDeleteEntry').addEventListener('click', () => {
      if ($('entryDeleteConfirm')) $('entryDeleteConfirm').style.display = 'none';
    });
  }
  if ($('btnConfirmDeleteEntry')) {
    $('btnConfirmDeleteEntry').addEventListener('click', async () => {
      if (!state.scenario || !state.drawerEntry?.rel_path) return;
      const rel = state.drawerEntry.rel_path;
      const res = await callTool('ui_delete_entry', { scenario: state.scenario, rel_path: rel });
      if (res?.ok) {
        if (res.overview && state.data?.active) state.data.active.overview = res.overview;
        closeEntryOverlay();
        renderLore();
        showToast(`Deleted ${rel}`);
      }
    });
  }
  if ($('btnNewCardToggle')) {
    $('btnNewCardToggle').addEventListener('click', () => {
      const box = $('newCardBox');
      if (!box) return;
      const next = box.style.display === 'none';
      box.style.display = next ? 'flex' : 'none';
      if (next && $('newCardTitle')) $('newCardTitle').focus();
    });
  }
  if ($('btnNewCardCancel')) {
    $('btnNewCardCancel').addEventListener('click', () => {
      if ($('newCardBox')) $('newCardBox').style.display = 'none';
    });
  }
  if ($('btnNewCardSubmit')) {
    $('btnNewCardSubmit').addEventListener('click', async () => {
      if (!state.scenario) return showToast('Select or create a scenario first');
      const title = $('newCardTitle')?.value.trim();
      if (!title) return showToast('Enter a name or title');
      const kind = $('newCardKind')?.value || 'npc';
      const rawTrigs = $('newCardTriggers')?.value || '';
      const triggers = rawTrigs.split(',').map((s) => s.trim()).filter(Boolean);
      const res = await callTool('ui_create_entry', {
        scenario: state.scenario,
        kind,
        title,
        triggers: triggers.length ? triggers : null,
      });
      if (res?.ok) {
        if (res.overview && state.data?.active) state.data.active.overview = res.overview;
        $('newCardTitle').value = '';
        if ($('newCardTriggers')) $('newCardTriggers').value = '';
        $('newCardBox').style.display = 'none';
        renderLore();
        await openEntryOverlay(res.rel_path);
        // Jump straight into edit mode so the user can fill in details immediately
        if (!state.drawerEditing) $('btnToggleEditEntry').click();
        showToast(`Created ${res.rel_path}`);
      }
    });
  }
  if ($('btnCopyVaultPath')) {
    $('btnCopyVaultPath').addEventListener('click', async () => {
      const p = state.data?.vault_info?.vault_path || state.data?.vault || '';
      if (!p) return;
      try { await navigator.clipboard.writeText(p); showToast('Copied vault folder path'); }
      catch { showToast(p); }
    });
  }
  if ($('btnSaveVaultPath')) {
    $('btnSaveVaultPath').addEventListener('click', async () => {
      const p = $('vaultPathInput')?.value.trim();
      if (!p) return showToast('Enter a folder path to switch vault');
      const res = await callTool('ui_configure_vault', { vault_path: p });
      if (res?.ok && res?.dashboard) {
        $('vaultPathInput').value = '';
        state.scenario = res.dashboard.active?.slug || null;
        state.sessionFile = null;
        applyDashboard(res.dashboard);
        showToast(`Vault switched to ${res.vault_info?.vault_path || p}`);
      }
    });
  }
  if ($('btnResetVaultPath')) {
    $('btnResetVaultPath').addEventListener('click', async () => {
      const res = await callTool('ui_configure_vault', { vault_path: '' });
      if (res?.ok && res?.dashboard) {
        if ($('vaultPathInput')) $('vaultPathInput').value = '';
        state.scenario = res.dashboard.active?.slug || null;
        state.sessionFile = null;
        applyDashboard(res.dashboard);
        showToast('Switched to built-in plugin vault');
      }
    });
  }
  $('btnPinEntry').addEventListener('click', async () => {
    if (!state.drawerEntry || !state.canUpdateContext) return;
    const title = state.drawerEntry.frontmatter?.name || state.drawerEntry.frontmatter?.title || state.drawerEntry.rel_path;
    await app.updateModelContext({
      content: [{ type: 'text', text: `[Pinned Lore: ${title} (${state.drawerEntry.rel_path})]\n\n${state.drawerEntry.content}`, _meta: { 'com.google.antigravity/ui': { label: `Lore: ${title}` } } }],
    });
    showToast(`Pinned ${title}`);
  });

  // Sheets drawer events
  $('btnAddClock').addEventListener('click', async () => {
    if (!state.scenario) return;
    const name = $('newClockName').value.trim();
    if (!name) return;
    const res = await callTool('ui_update_world_state', { scenario: state.scenario, tick_clock: { name, delta: 0, segments: Number($('newClockSegs').value || 4) } });
    if (res?.state) { state.data.active.overview.state = res.state; $('newClockName').value = ''; renderSheets(); }
  });
  $('btnAddEvent').addEventListener('click', async () => {
    if (!state.scenario) return;
    const ev = $('newEventInput').value.trim();
    if (!ev) return;
    const res = await callTool('ui_update_world_state', { scenario: state.scenario, add_upcoming_event: ev });
    if (res?.state) { state.data.active.overview.state = res.state; $('newEventInput').value = ''; renderSheets(); }
  });
  $('btnCreateSheet').addEventListener('click', async () => {
    if (!state.scenario) return;
    const name = $('newSheetName').value.trim();
    if (!name) return;
    const res = await callTool('ui_create_sheet', { scenario: state.scenario, character: name, ruleset: $('newSheetRuleset').value || null });
    if (res?.sheet) { $('newSheetName').value = ''; await refreshDashboard(); showToast(`Created sheet: ${name}`); }
  });

  // Oracle drawer events
  async function runRoll(action, params) {
    const res = await callTool('ui_roll_action', { action, scenario: state.scenario, params });
    if (res?.result) {
      if (state.data?.active && res.roll_log) state.data.active.roll_log = res.roll_log;
      else state.localRolls.unshift({ ts: new Date().toTimeString().slice(0, 8), ...res.result });
      renderOracles();
      showToast(formatRollSummary(res.result).slice(0, 72));
    }
  }
  $('btnFateRoll').addEventListener('click', () => runRoll('fate', {
    question: $('fateQuestion').value.trim() || 'Does it go as expected?',
    likelihood: $('fateLikelihood').value,
  }));
  $('btnSceneCheck').addEventListener('click', () => runRoll('scene', {}));
  document.querySelectorAll('.quick-oracle').forEach((b) => b.addEventListener('click', () => runRoll('oracle', { table_name: b.dataset.table, count: 1 })));
  $('btnRollTable').addEventListener('click', () => { const t = $('oracleTableSelect').value; if (t) runRoll('oracle', { table_name: t, count: 1 }); });
  $('btnRollDice').addEventListener('click', () => runRoll('dice', { expression: $('diceExpr').value.trim() || '2d6' }));
  document.querySelectorAll('.quick-dice').forEach((b) => b.addEventListener('click', () => { $('diceExpr').value = b.dataset.expr; runRoll('dice', { expression: b.dataset.expr }); }));

  // Oracle Pack (.oraclepack.json) Export / Import UI
  if ($('btnExportOraclePack')) {
    $('btnExportOraclePack').addEventListener('click', async () => {
      const res = await callTool('ui_export_oracle_pack', {
        scenario: state.scenario || null,
        export_name: state.scenario ? `${state.scenario}-oracles` : 'vault-oracles',
        save_file: true,
      });
      if (res?.ok) {
        $('oraclePackIoTitle').textContent = `Exported: ${res.slug}.oraclepack.json (${res.file_count} file(s))`;
        $('oraclePackIoText').value = res.pack_json || '';
        $('btnOraclePackCopy').style.display = '';
        $('btnOraclePackLoadFile').style.display = 'none';
        $('btnOraclePackImportSubmit').style.display = 'none';
        $('oraclePackIoBox').classList.add('open');
        showToast(res.saved_path ? `Saved to _oracles/exports/${res.slug}.oraclepack.json` : 'Oracle pack exported');
      }
    });
  }
  if ($('btnImportOraclePackToggle')) {
    $('btnImportOraclePackToggle').addEventListener('click', () => {
      $('oraclePackIoTitle').textContent = 'Import .oraclepack.json';
      $('oraclePackIoText').value = '';
      $('btnOraclePackCopy').style.display = 'none';
      $('btnOraclePackLoadFile').style.display = '';
      $('btnOraclePackImportSubmit').style.display = '';
      $('oraclePackIoBox').classList.add('open');
    });
  }
  if ($('btnOraclePackIoClose')) {
    $('btnOraclePackIoClose').addEventListener('click', () => $('oraclePackIoBox').classList.remove('open'));
  }
  if ($('btnOraclePackCopy')) {
    $('btnOraclePackCopy').addEventListener('click', async () => {
      try { await navigator.clipboard.writeText($('oraclePackIoText').value); showToast('Copied oracle pack JSON'); }
      catch { $('oraclePackIoText').select(); document.execCommand('copy'); showToast('Copied oracle pack JSON'); }
    });
  }
  if ($('btnOraclePackLoadFile')) {
    $('btnOraclePackLoadFile').addEventListener('click', () => $('oraclePackFileInput').click());
  }
  if ($('oraclePackFileInput')) {
    $('oraclePackFileInput').addEventListener('change', async (ev) => {
      const f = ev.target.files?.[0];
      if (!f) return;
      $('oraclePackIoText').value = await f.text();
      ev.target.value = '';
    });
  }
  if ($('btnOraclePackImportSubmit')) {
    $('btnOraclePackImportSubmit').addEventListener('click', async () => {
      const raw = $('oraclePackIoText').value.trim();
      if (!raw) return;
      const res = await callTool('ui_import_oracle_pack', {
        pack_json: raw,
        overwrite: true,
        active_scenario: state.scenario || null,
      });
      if (res?.ok) {
        if (res.global_oracles && state.data) state.data.global_oracles = res.global_oracles;
        if (state.data?.active) {
          if (res.oracles) state.data.active.oracles = res.oracles;
          if (state.data.active.overview) {
            if (res.available_oracle_bundles) state.data.active.overview.available_oracle_bundles = res.available_oracle_bundles;
            if (res.oracle_bundles) state.data.active.overview.oracle_bundles = res.oracle_bundles;
          }
        }
        $('oraclePackIoBox').classList.remove('open');
        renderOracles();
        showToast(`Installed oracle pack: ${res.name || res.slug} (${(res.installed_files || []).length} file(s))`);
      }
    });
  }

