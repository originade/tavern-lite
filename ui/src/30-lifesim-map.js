  // --- Life-Sim 2-Tier Visual Map Renderer, Pin-Drop Editor & Travel Dispatcher ---
  async function fetchMapImageUri(slug, file, mtime = 0, venueId = null) {
    if (!slug || !file) return null;
    const scope = venueId ? `venue:${venueId}` : 'world';
    const key = `${slug}::${scope}::${file}::${mtime || 0}`;
    if (state.mapImageCache[key]) return state.mapImageCache[key];
    if (state.mapImageInFlight[key]) return state.mapImageInFlight[key];
    const args = venueId ? { scenario: slug, venue_id: venueId } : { scenario: slug };
    const req = callTool('ui_get_map_image', args).then((res) => {
      delete state.mapImageInFlight[key];
      if (res?.available && res?.data_uri) {
        state.mapImageCache[key] = res.data_uri;
        return res.data_uri;
      }
      return null;
    }).catch(() => {
      delete state.mapImageInFlight[key];
      return null;
    });
    state.mapImageInFlight[key] = req;
    return req;
  }

  function getMapTimeOfDayTheme(timeStr) {
    const m = String(timeStr || '').match(/(\d{1,2}):(\d{2})/);
    const hr = m ? Number(m[1]) : 12;
    if (hr >= 5 && hr < 9) return { cls: 'tod-morning', icon: '🌅', label: 'Morning' };
    if (hr >= 9 && hr < 17) return { cls: 'tod-day', icon: '☀', label: 'Day' };
    if (hr >= 17 && hr < 20) return { cls: 'tod-golden', icon: '🌇', label: 'Golden Hour' };
    return { cls: 'tod-night', icon: '🌙', label: 'Night' };
  }

  function computeCityFallbackLayout(grouped) {
    const numD = Math.max(1, grouped.length);
    const cols = numD <= 1 ? 1 : (numD <= 4 ? 2 : 3);
    const rows = Math.ceil(numD / cols);
    const padX = 0.07;
    const padTop = 0.14;
    const padBottom = 0.16;
    const gapX = 0.04;
    const gapY = 0.05;
    const cellW = (1 - padX * 2 - gapX * (cols - 1)) / cols;
    const cellH = (1 - padTop - padBottom - gapY * (rows - 1)) / rows;
    const blocks = [];
    const pinByVenue = {};
    grouped.forEach((grp, idx) => {
      const c = idx % cols;
      const r = Math.floor(idx / cols);
      const bx = padX + c * (cellW + gapX);
      const by = padTop + r * (cellH + gapY);
      blocks.push({ district: grp.district, x: bx, y: by, w: cellW, h: cellH });
      const locs = grp.locations || [];
      const lCols = locs.length <= 1 ? 1 : 2;
      const lRows = Math.max(1, Math.ceil(locs.length / lCols));
      locs.forEach((loc, li) => {
        const lc = li % lCols;
        const lr = Math.floor(li / lCols);
        const px = bx + cellW * ((lc + 0.5) / lCols);
        const py = by + 0.05 + (cellH - 0.07) * ((lr + 0.5) / lRows);
        pinByVenue[loc.id] = {
          x: Math.max(0.08, Math.min(0.92, px)),
          y: Math.max(0.16, Math.min(0.84, py)),
        };
      });
    });
    return { blocks, pinByVenue };
  }

  function renderCityFallbackSvg(blocks, isLight) {
    const bg = isLight ? '#dce4ee' : '#121722';
    const gridCol = isLight ? 'rgba(30,45,70,0.08)' : 'rgba(140,165,205,0.08)';
    const roadCol = isLight ? '#c4d0df' : '#1d2638';
    const blockFill = isLight ? '#edf2f8' : '#1a2130';
    const blockStroke = isLight ? '#9eb0c7' : '#33415c';
    const labelCol = isLight ? '#3d4d66' : '#8ea0bd';

    const roads = [];
    for (let i = 1; i < blocks.length; i++) {
      const a = blocks[i - 1];
      const b = blocks[i];
      const ax = (a.x + a.w / 2) * 1000;
      const ay = (a.y + a.h / 2) * 620;
      const bx = (b.x + b.w / 2) * 1000;
      const by = (b.y + b.h / 2) * 620;
      roads.push(`<path d="M ${ax.toFixed(1)} ${ay.toFixed(1)} L ${bx.toFixed(1)} ${ay.toFixed(1)} L ${bx.toFixed(1)} ${by.toFixed(1)}" fill="none" stroke="${roadCol}" stroke-width="18" stroke-linecap="round" stroke-linejoin="round" />`);
    }
    const blockSvg = blocks.map((b) => {
      const x = (b.x * 1000).toFixed(1);
      const y = (b.y * 620).toFixed(1);
      const w = (b.w * 1000).toFixed(1);
      const h = (b.h * 620).toFixed(1);
      return `
        <g>
          <rect x="${x}" y="${y}" width="${w}" height="${h}" rx="16" fill="${blockFill}" stroke="${blockStroke}" stroke-width="2" />
          <text x="${(b.x * 1000 + 16).toFixed(1)}" y="${(b.y * 620 + 26).toFixed(1)}" fill="${labelCol}" font-size="14" font-weight="700" letter-spacing="1.2">${esc(String(b.district || 'District').toUpperCase())}</text>
        </g>`;
    }).join('');
    return `
      <svg class="map-vector-canvas" viewBox="0 0 1000 620" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
        <defs>
          <pattern id="cityGridPat" width="40" height="40" patternUnits="userSpaceOnUse">
            <path d="M 40 0 L 0 0 0 40" fill="none" stroke="${gridCol}" stroke-width="1"/>
          </pattern>
        </defs>
        <rect width="1000" height="620" fill="${bg}" />
        <rect width="1000" height="620" fill="url(#cityGridPat)" />
        ${roads.join('')}
        ${blockSvg}
      </svg>`;
  }

  function computeRoomLayoutRects(rooms) {
    const out = {};
    const list = Array.isArray(rooms) ? rooms : [];
    const autoRooms = [];
    list.forEach((rm) => {
      if (rm.rect && typeof rm.rect.x === 'number' && typeof rm.rect.y === 'number' && typeof rm.rect.w === 'number' && typeof rm.rect.h === 'number') {
        out[rm.id] = { x: rm.rect.x, y: rm.rect.y, w: rm.rect.w, h: rm.rect.h };
      } else {
        autoRooms.push(rm);
      }
    });
    const n = autoRooms.length;
    if (n > 0) {
      const padX = 0.08;
      const padTop = 0.16;
      const padBot = 0.22;
      const areaW = 1 - padX * 2;
      const areaH = 1 - padTop - padBot;
      const gap = 0.012;
      if (n === 1) {
        out[autoRooms[0].id] = { x: 0.18, y: 0.2, w: 0.64, h: 0.56 };
      } else if (n === 3) {
        const topW = (areaW - gap) / 2;
        const rowH = (areaH - gap) / 2;
        out[autoRooms[0].id] = { x: padX, y: padTop, w: topW, h: rowH };
        out[autoRooms[1].id] = { x: padX + topW + gap, y: padTop, w: topW, h: rowH };
        out[autoRooms[2].id] = { x: padX, y: padTop + rowH + gap, w: areaW, h: rowH };
      } else {
        const cols = n <= 2 ? n : (n <= 4 ? 2 : 3);
        const rows = Math.ceil(n / cols);
        const cellW = (areaW - gap * (cols - 1)) / cols;
        const cellH = (areaH - gap * (rows - 1)) / rows;
        autoRooms.forEach((rm, i) => {
          const c = i % cols;
          const r = Math.floor(i / cols);
          const isLastRow = r === rows - 1;
          const itemsInLast = n - r * cols;
          const spanW = (isLastRow && itemsInLast < cols)
            ? (areaW - gap * (itemsInLast - 1)) / itemsInLast
            : cellW;
          const rx = padX + c * (spanW + gap);
          const ry = padTop + r * (cellH + gap);
          out[rm.id] = { x: rx, y: ry, w: spanW, h: cellH };
        });
      }
    }
    return out;
  }

  function renderLocalBlueprintSvg(venue, roomLayouts, selectedRoomId, isLight) {
    const bg = isLight ? '#e4ebf4' : '#111620';
    const gridCol = isLight ? 'rgba(30,50,80,0.08)' : 'rgba(130,170,225,0.08)';
    const wallOuter = isLight ? '#384b68' : '#7b93ba';
    const roomFill = isLight ? '#f7faff' : '#182132';
    const roomCurFill = isLight ? '#fff2e8' : '#291f1a';
    const roomSelStroke = '#d97742';
    const roomStroke = isLight ? '#647999' : '#4a6084';
    const textCol = isLight ? '#2a384e' : '#b7c7e2';

    const rooms = Array.isArray(venue.rooms) ? venue.rooms : [];
    if (!rooms.length) {
      return `
        <svg class="map-vector-canvas" viewBox="0 0 1000 620" preserveAspectRatio="xMidYMid slice">
          <defs>
            <pattern id="bpGrid" width="32" height="32" patternUnits="userSpaceOnUse">
              <path d="M 32 0 L 0 0 0 32" fill="none" stroke="${gridCol}" stroke-width="1"/>
            </pattern>
          </defs>
          <rect width="1000" height="620" fill="${bg}" />
          <rect width="1000" height="620" fill="url(#bpGrid)" />
          <rect x="140" y="110" width="720" height="370" rx="12" fill="${roomFill}" stroke="${wallOuter}" stroke-width="4" />
          <rect x="150" y="120" width="700" height="350" rx="8" fill="none" stroke="${roomStroke}" stroke-width="1.5" stroke-dasharray="6 5" />
          <text x="500" y="290" text-anchor="middle" fill="${textCol}" font-size="22" font-weight="700">${esc(venue.name)}</text>
          <text x="500" y="322" text-anchor="middle" fill="${roomStroke}" font-size="13">Single interior space · Use ⋯ → Edit Pins to click &amp; add rooms</text>
        </svg>`;
    }

    let minX = 1, minY = 1, maxX = 0, maxY = 0;
    const roomShapes = rooms.map((rm) => {
      const r = roomLayouts[rm.id] || { x: 0.2, y: 0.2, w: 0.3, h: 0.3 };
      minX = Math.min(minX, r.x);
      minY = Math.min(minY, r.y);
      maxX = Math.max(maxX, r.x + r.w);
      maxY = Math.max(maxY, r.y + r.h);
      const x = r.x * 1000;
      const y = r.y * 620;
      const w = r.w * 1000;
      const h = r.h * 620;
      const isCur = Boolean(rm.is_current);
      const isSel = selectedRoomId === rm.id;
      const fill = isCur ? roomCurFill : roomFill;
      const stroke = (isCur || isSel) ? roomSelStroke : roomStroke;
      const sw = (isCur || isSel) ? 3 : 2;
      return `
        <g class="bp-room-hit" data-blueprint-room="${esc(rm.id)}" style="cursor:pointer;">
          <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" rx="6" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" />
          <text x="${(x + 14).toFixed(1)}" y="${(y + 24).toFixed(1)}" fill="${textCol}" font-size="13" font-weight="700" opacity="0.88">${esc(rm.name.toUpperCase())}</text>
        </g>`;
    }).join('');

    const ox = Math.max(20, minX * 1000 - 12);
    const oy = Math.max(20, minY * 620 - 12);
    const ow = Math.min(960, (maxX - minX) * 1000 + 24);
    const oh = Math.min(580, (maxY - minY) * 620 + 24);

    return `
      <svg class="map-vector-canvas" viewBox="0 0 1000 620" preserveAspectRatio="xMidYMid slice">
        <defs>
          <pattern id="bpGrid" width="32" height="32" patternUnits="userSpaceOnUse">
            <path d="M 32 0 L 0 0 0 32" fill="none" stroke="${gridCol}" stroke-width="1"/>
          </pattern>
        </defs>
        <rect width="1000" height="620" fill="${bg}" />
        <rect width="1000" height="620" fill="url(#bpGrid)" />
        <rect x="${ox.toFixed(1)}" y="${oy.toFixed(1)}" width="${ow.toFixed(1)}" height="${oh.toFixed(1)}" rx="10" fill="none" stroke="${wallOuter}" stroke-width="4" />
        ${roomShapes}
      </svg>`;
  }

  function enterLocalMap(venueId) {
    if (!venueId) return;
    state.mapView = 'local';
    state.activeLocalVenueId = venueId;
    state.selectedMapVenueId = venueId;
    state.selectedMapRoomId = null;
    state.mapQuickAdd = null;
    state.mapMenuOpen = false;
    state.mapListOpen = false;
    state.pendingForceTravel = null;
    renderMap();
  }

  function exitLocalMap() {
    state.mapView = 'city';
    state.activeLocalVenueId = null;
    state.selectedMapRoomId = null;
    state.mapQuickAdd = null;
    state.mapMenuOpen = false;
    state.pendingForceTravel = null;
    renderMap();
  }

  async function requestCityMap() {
    const active = state.data?.active;
    if (!active || !state.canSendMessage) return;
    const locs = active.sim?.map?.locations || [];
    const summary = locs.length
      ? locs.map((l) => `${l.name}${l.district ? ` (${l.district})` : ''}`).join(', ')
      : 'our starting districts and anchor venues';
    state.mapMenuOpen = false;
    renderMap();
    await sendChat(
      `[HUD] Generate a label-free 16:9 isometric city/neighborhood diorama map for scenario \`${active.slug}\` `
      + `(SimCity / Sims 4 architectural illustration style, crisp daylight lighting, ZERO text, ZERO labels, ZERO UI overlays, ZERO people) `
      + `featuring: ${summary}. Convert/save as PNG to \`scenarios/${active.slug}/assets/maps/world.png\`, `
      + `set \`map_image: "assets/maps/world.png"\` via \`upsert_location\`, and refresh the HUD.`
    );
    showToast('Requested City Map art');
  }

  async function requestLocalMap(venue) {
    const active = state.data?.active;
    if (!active || !state.canSendMessage || !venue) return;
    const roomNames = (venue.rooms || []).map((r) => r.name).join(', ');
    const roomClause = roomNames ? ` with cutaway rooms: ${roomNames}` : '';
    state.mapMenuOpen = false;
    renderMap();
    await sendChat(
      `[HUD] Generate a label-free 16:9 isometric cutaway interior floorplan diorama for scenario \`${active.slug}\`, `
      + `venue "${venue.name}" (id \`${venue.id}\`)${roomClause} on a clean dark-slate background `
      + `(Sims 4 interior cutaway diorama style, ZERO text, ZERO labels, ZERO UI overlays, ZERO people). `
      + `Convert/save as PNG to \`scenarios/${active.slug}/assets/maps/venues/${venue.id}.png\`, `
      + `set \`local_map_image: "assets/maps/venues/${venue.id}.png"\` via \`upsert_location\`, and refresh the HUD.`
    );
    showToast(`Requested Local Map for ${venue.name}`);
  }

  async function travelToDestination(destination, room = null, force = false) {
    if (!state.scenario || !destination) return;
    const res = await callTool('ui_travel_to', {
      scenario: state.scenario,
      destination,
      room: room || null,
      force: Boolean(force),
      gm_reveal: Boolean(state.gmReveal),
    });
    if (!res) return;
    if (res.ok === false && res.closed) {
      state.pendingForceTravel = {
        destination,
        room: room || null,
        message: res.message || `${res.venue_name || destination} is currently closed.`,
      };
      renderMap();
      showToast(res.message || 'Location is closed');
      return;
    }
    if (!res.ok) return;

    state.pendingForceTravel = null;
    if (state.data?.active) {
      if (res.state && state.data.active.overview) {
        state.data.active.overview.state = res.state;
      }
      if (res.sim) state.data.active.sim = res.sim;
      if (res.needs) state.data.active.needs = res.needs;
      if (res.backdrop_info) state.data.active.backdrop_info = res.backdrop_info;
      state.lastSnapshotKey = computeSnapshotKey(state.data);
    }

    renderHeader();
    renderSceneBanner();
    renderMap();

    const mins = Number(res.minutes_elapsed || 0);
    const travelTag = res.transition_type === 'room_hop'
      ? (mins > 0 ? `Room hop · +${mins}m` : 'Room hop')
      : (mins > 0 ? `+${mins}m` : 'Arrived');
    const timeTag = res.clock?.time ? ` (${res.clock.time})` : '';
    showToast(`Arrived at ${res.location || destination} · ${travelTag}${timeTag}`);

    setTab('story');

    if (state.canSendMessage) {
      const prompt = res.dispatch_prompt || (
        res.transition_type === 'room_hop'
          ? `/turn (${state.scenario}) [HUD] [OOC: Room hop to ${res.location || destination}. Warm continuation inside the current scene.]`
          : `/turn (${state.scenario}) [HUD] [OOC: Scene transition — arrived at ${res.location || destination}. Treat as a fresh scene arrival at the new venue.]`
      );
      markAwaitingNarrator();
      await sendChat(prompt);
    }
  }

  function getMapCameraKey(slug, isLocal, localVenue) {
    return `${slug || ''}::${isLocal && localVenue ? `local::${localVenue.id}` : 'city'}`;
  }

  function getOrCreateMapCamera(camKey, defaultAspect) {
    if (!state.mapCameras[camKey]) {
      state.mapCameras[camKey] = {
        scale: 1,
        tx: 0,
        ty: 0,
        aspect: defaultAspect || (16 / 9),
        initialized: false,
        fitMode: false,
      };
    }
    return state.mapCameras[camKey];
  }

  function computeMapBaseBox(vpW, vpH, aspect) {
    const safeAspect = (Number.isFinite(aspect) && aspect > 0.25 && aspect < 6) ? aspect : (16 / 9);
    let baseW = vpW;
    let baseH = vpH;
    if (vpW / vpH < safeAspect) {
      baseH = vpH;
      baseW = vpH * safeAspect;
    } else {
      baseW = vpW;
      baseH = vpW / safeAspect;
    }
    const fitScale = Math.min(vpW / baseW, vpH / baseH);
    const minScale = Math.max(0.25, Math.min(1, fitScale));
    const maxScale = 2.8;
    return { baseW, baseH, fitScale, minScale, maxScale };
  }

  function clampMapCamera(cam, vpW, vpH, baseW, baseH, minScale, maxScale) {
    cam.scale = Math.max(minScale, Math.min(maxScale, Number(cam.scale) || 1));
    const sw = baseW * cam.scale;
    const sh = baseH * cam.scale;
    if (sw <= vpW + 0.5) {
      cam.tx = (vpW - sw) / 2;
    } else {
      cam.tx = Math.max(vpW - sw, Math.min(0, cam.tx));
    }
    if (sh <= vpH + 0.5) {
      cam.ty = (vpH - sh) / 2;
    } else {
      cam.ty = Math.max(vpH - sh, Math.min(0, cam.ty));
    }
  }

  function applyMapCamera(stageEl, viewportEl, cam, focusPin) {
    if (!stageEl || !viewportEl || !cam) return null;
    const vpW = viewportEl.clientWidth;
    const vpH = viewportEl.clientHeight;
    if (vpW < 10 || vpH < 10) return null;
    const box = computeMapBaseBox(vpW, vpH, cam.aspect);
    if (!cam.initialized) {
      cam.scale = 1;
      cam.fitMode = false;
      const fx = focusPin && Number.isFinite(focusPin.x) ? focusPin.x : 0.5;
      const fy = focusPin && Number.isFinite(focusPin.y) ? focusPin.y : 0.5;
      cam.tx = (vpW / 2) - (fx * box.baseW * cam.scale);
      cam.ty = (vpH / 2) - (fy * box.baseH * cam.scale);
      cam.initialized = true;
    } else if (cam.fitMode) {
      cam.scale = box.fitScale;
    }
    clampMapCamera(cam, vpW, vpH, box.baseW, box.baseH, box.minScale, box.maxScale);
    stageEl.style.width = `${box.baseW.toFixed(2)}px`;
    stageEl.style.height = `${box.baseH.toFixed(2)}px`;
    stageEl.style.transform = `translate3d(${cam.tx.toFixed(2)}px, ${cam.ty.toFixed(2)}px, 0) scale(${cam.scale.toFixed(4)})`;
    const pinScale = Math.max(0.55, Math.min(1.05, 1 / Math.pow(cam.scale, 0.72)));
    stageEl.style.setProperty('--map-pin-scale', pinScale.toFixed(3));
    const canPan = (box.baseW * cam.scale > vpW + 1) || (box.baseH * cam.scale > vpH + 1);
    viewportEl.classList.toggle('can-pan', canPan);
    const fitBtn = $('btnMapZoomFit');
    if (fitBtn) {
      const isFit = Math.abs(cam.scale - box.fitScale) < 0.025 && box.fitScale < 0.98;
      fitBtn.classList.toggle('active', isFit);
      fitBtn.title = isFit ? 'Fill viewport height (100%)' : 'Fit entire map in view';
    }
    return { vpW, vpH, ...box };
  }

  function zoomMapCameraAt(stageEl, viewportEl, cam, nextScale, anchorX, anchorY) {
    if (!stageEl || !viewportEl || !cam) return;
    const vpW = viewportEl.clientWidth;
    const vpH = viewportEl.clientHeight;
    if (vpW < 10 || vpH < 10) return;
    const box = computeMapBaseBox(vpW, vpH, cam.aspect);
    const prevScale = cam.scale || 1;
    const clampedScale = Math.max(box.minScale, Math.min(box.maxScale, nextScale));
    if (Math.abs(clampedScale - prevScale) < 0.0005) return;
    const worldX = (anchorX - cam.tx) / prevScale;
    const worldY = (anchorY - cam.ty) / prevScale;
    cam.scale = clampedScale;
    cam.fitMode = Math.abs(clampedScale - box.fitScale) < 0.02 && box.fitScale < 0.98;
    cam.tx = anchorX - worldX * clampedScale;
    cam.ty = anchorY - worldY * clampedScale;
    applyMapCamera(stageEl, viewportEl, cam, null);
  }

  function renderMap() {
    const panel = $('panelMap');
    if (!panel) return;
    const active = state.data?.active;
    const ov = active?.overview || {};
    const feats = getActiveFeatures(ov);
    const mapData = active?.sim?.map;
    const mapEnabled = Boolean(
      active
      && feats.has('lifesim')
      && ov.lifesim_config?.modules?.map !== false
      && mapData
      && mapData.enabled !== false
    );
    if (!mapEnabled) {
      panel.innerHTML = '';
      if (state.activeTab === 'map') setTab('story');
      return;
    }

    const presence = active?.sim?.presence || null;
    const schedEnabled = Boolean(ov.lifesim_config?.modules?.schedules !== false && presence && presence.enabled !== false);
    const byLoc = presence?.by_location || {};
    const locations = Array.isArray(mapData.locations) ? mapData.locations : [];
    const byId = {};
    locations.forEach((l) => { byId[l.id] = l; });
    const grouped = Array.isArray(mapData.districts_grouped) && mapData.districts_grouped.length
      ? mapData.districts_grouped
      : (() => {
          const order = [];
          const mapByD = {};
          locations.forEach((loc) => {
            const d = (loc.district || '').trim() || 'General';
            if (!mapByD[d]) { mapByD[d] = []; order.push(d); }
            mapByD[d].push(loc);
          });
          return order.map((d) => ({ district: d, locations: mapByD[d] }));
        })();

    // Validate local view target still exists
    if (state.mapView === 'local' && (!state.activeLocalVenueId || !byId[state.activeLocalVenueId])) {
      state.mapView = 'city';
      state.activeLocalVenueId = null;
    }
    const isLocal = state.mapView === 'local';
    const localVenue = isLocal ? byId[state.activeLocalVenueId] : null;
    const isLight = state.theme === 'light';
    const tod = getMapTimeOfDayTheme(ov.state?.time || mapData.clock?.time || '12:00');
    const scenarioTitle = ov.scenario || active.slug;
    const hiddenCount = Number(presence?.hidden_count || 0);
    const pending = state.pendingForceTravel;

    const renderForceBar = (destId, roomId, msg) => `
      <div class="map-force-bar">
        <span style="flex:1;">${esc(msg)}</span>
        <button type="button" class="btn btn-xs btn-danger map-force-confirm" data-dest="${esc(destId)}" data-room="${esc(roomId || '')}">Force Travel</button>
        <button type="button" class="btn btn-xs btn-ghost map-force-cancel">Cancel</button>
      </div>`;

    // Floating Top-Left Breadcrumb
    const floatTlHtml = isLocal && localVenue
      ? `
        <div class="map-float-tl">
          <button type="button" id="btnMapBackCity" class="map-float-btn" title="Back to City Overworld">← City Map</button>
          <span class="map-float-pill">
            <span class="map-pin-dot" style="background:${localVenue.is_current ? 'var(--accent)' : (localVenue.is_open === false ? 'var(--danger)' : 'var(--good)')};"></span>
            <span>${esc(localVenue.name)}</span>
          </span>
        </div>`
      : `
        <div class="map-float-tl">
          <span class="map-float-pill" title="${esc(scenarioTitle)} · ${esc(tod.label)}">🗺 ${esc(scenarioTitle)}</span>
        </div>`;

    // Floating Top-Right Minimal Solid Controls
    const gmPeekBtnHtml = schedEnabled
      ? `<button type="button" id="btnGmPeek" class="map-float-btn ${state.gmReveal ? 'active' : ''}" title="GM Peek — toggle to reveal private off-screen NPC locations${hiddenCount && !state.gmReveal ? ` (${hiddenCount} unseen)` : ''}">👁 ${state.gmReveal ? 'Peek On' : 'Peek'}</button>`
      : '';
    const editDoneHtml = state.mapEditPins
      ? `<span class="map-edit-hint">+ Click map to add</span><button type="button" id="btnMapDonePins" class="map-float-btn active">✓ Done Pins</button>`
      : '';
    const artTargetVenue = localVenue || (state.selectedMapVenueId ? byId[state.selectedMapVenueId] : null);
    const mapMenuPopHtml = state.mapMenuOpen
      ? `
        <div id="mapMenuPopover" class="solid-popover map-menu-popover">
          <div class="popover-head"><span>Map Tools</span></div>
          <button type="button" id="btnMapEditPinsToggle" class="popover-menu-btn ${state.mapEditPins ? 'active' : ''}">✎ ${state.mapEditPins ? 'Exit Edit Pins' : 'Edit Pins'}</button>
          ${state.canSendMessage ? `<button type="button" id="btnGenCityMap" class="popover-menu-btn">✨ City Map</button>` : ''}
          ${state.canSendMessage && artTargetVenue ? `<button type="button" id="btnGenLocalMap" class="popover-menu-btn">✨ Local Map (${esc(artTargetVenue.name)})</button>` : ''}
          <button type="button" id="btnMapBackStory" class="popover-menu-btn">← Back to Story</button>
        </div>`
      : '';

    const floatTrHtml = `
      <div class="map-float-tr">
        ${editDoneHtml}
        ${gmPeekBtnHtml}
        <button type="button" id="btnMapListToggle" class="map-float-btn ${state.mapListOpen ? 'active' : ''}" title="Toggle Districts &amp; Venues List">☰ List</button>
        <div class="map-menu-wrap">
          <button type="button" id="btnMapMenu" class="map-float-btn ${state.mapMenuOpen ? 'active' : ''}" title="Map menu: Edit Pins &amp; Art Generation">⋯</button>
          ${mapMenuPopHtml}
        </div>
      </div>`;

    // Stage Canvas + Pins (Tier 1 City vs Tier 2 Local)
    let stageBgHtml = '';
    let pinsHtml = '';
    let inspectorHtml = '';
    let needImageFetch = null; // { file, mtime, venueId }

    if (isLocal && localVenue) {
      const rooms = Array.isArray(localVenue.rooms) ? localVenue.rooms : [];
      const roomLayouts = computeRoomLayoutRects(rooms);
      const hasLocalImg = Boolean(localVenue.local_map_image_available && localVenue.local_map_image_file);
      if (hasLocalImg) {
        stageBgHtml = `
          <div id="mapCanvasLoading" class="map-canvas-loading">Loading local floorplan...</div>
          <img id="mapCanvasImg" class="map-stage-img" style="display:none;" alt="${esc(localVenue.name)} floorplan" />`;
        needImageFetch = {
          file: localVenue.local_map_image_file,
          mtime: localVenue.local_map_image_mtime || 0,
          venueId: localVenue.id,
        };
      } else {
        stageBgHtml = renderLocalBlueprintSvg(localVenue, roomLayouts, state.selectedMapRoomId, isLight);
      }

      const venueNpcs = Array.isArray(byLoc[localVenue.id]?.npcs) ? byLoc[localVenue.id].npcs : [];
      pinsHtml = rooms.map((rm) => {
        const rect = roomLayouts[rm.id] || { x: 0.35, y: 0.35, w: 0.3, h: 0.3 };
        const px = (rm.pin && typeof rm.pin.x === 'number') ? rm.pin.x : (rect.x + rect.w / 2);
        const py = (rm.pin && typeof rm.pin.y === 'number') ? rm.pin.y : (rect.y + rect.h / 2);
        const leftPct = Math.max(3, Math.min(97, px * 100));
        const topPct = Math.max(8, Math.min(92, py * 100));
        const rmCur = Boolean(rm.is_current);
        const rmOpen = rm.is_open !== false;
        const cls = rmCur ? 'pin-current' : (!rmOpen ? 'pin-closed' : 'pin-open');
        const selCls = state.selectedMapRoomId === rm.id ? 'is-selected' : '';
        const dragCls = state.mapEditPins ? 'draggable' : '';
        const rmNpcs = venueNpcs.filter((n) => n.room_id === rm.id);
        const npcBadge = rmNpcs.length
          ? `<span class="map-pin-npc-tag">${esc(rmNpcs[0].name.split(/\s+/)[0])}${rmNpcs.length > 1 ? ` +${rmNpcs.length - 1}` : ''}</span>`
          : '';
        const youBadge = rmCur ? '<span class="map-pin-you">You</span>' : '';
        return `
          <button type="button" class="map-pin ${cls} ${selCls} ${dragCls}" data-pin-kind="room" data-pin-venue="${esc(localVenue.id)}" data-pin-room="${esc(rm.id)}" style="left:${leftPct.toFixed(2)}%;top:${topPct.toFixed(2)}%;" title="${esc(rm.name)}">
            <span class="map-pin-dot"></span>
            <span>${esc(rm.name)}</span>
            ${youBadge}
            ${npcBadge}
          </button>`;
      }).join('');

      // Bottom Inspector Card in Local View (selected room or whole venue)
      const selRoom = state.selectedMapRoomId ? rooms.find((r) => r.id === state.selectedMapRoomId) : null;
      const isVenueCur = Boolean(localVenue.is_current);
      const effVenueMins = Number(localVenue.effective_travel_minutes ?? localVenue.travel_minutes ?? mapData.default_travel_minutes ?? 15);
      if (selRoom) {
        const rmCur = Boolean(selRoom.is_current);
        const rmOpen = selRoom.is_open !== false;
        const rmMins = Number(selRoom.effective_travel_minutes ?? (isVenueCur ? (mapData.room_hop_minutes || 0) : effVenueMins));
        const rmNpcs = venueNpcs.filter((n) => n.room_id === selRoom.id);
        const npcRow = rmNpcs.length
          ? `<div class="map-npc-row">${rmNpcs.map((n) => `<button type="button" class="map-npc-badge ${n.fog_hidden ? 'fog-peek' : ''}" data-rel="${esc(n.rel_path || `cast/${n.slug}.md`)}">${n.fog_hidden ? '👁 ' : ''}${esc(n.name)}${n.activity ? `<span style="opacity:0.72;">· ${esc(n.activity)}</span>` : ''}</button>`).join('')}</div>`
          : '';
        const showForce = pending && pending.destination === localVenue.id && pending.room === selRoom.id;
        const moveLabel = rmCur
          ? 'Here Now'
          : (isVenueCur ? `Move Here (${rmMins}m)` : `Go Here (${rmMins}m)`);
        inspectorHtml = `
          <div class="map-inspector" id="mapInspector">
            <div class="map-inspector-head">
              <span class="map-inspector-title">${esc(selRoom.name)}</span>
              <span class="map-travel-badge">${esc(localVenue.name)}</span>
              <span class="map-status-pill ${rmOpen ? 'map-status-open' : 'map-status-closed'}">${rmOpen ? 'Open' : 'Closed'}</span>
              <span class="spacer"></span>
              <button type="button" class="btn btn-xs btn-ghost" id="btnDismissInspector" title="Dismiss">✕</button>
            </div>
            ${selRoom.description ? `<div class="map-inspector-desc">${esc(selRoom.description)}</div>` : ''}
            ${npcRow}
            ${showForce ? renderForceBar(localVenue.id, selRoom.id, pending.message) : ''}
            <div class="map-inspector-actions">
              <button type="button" class="btn btn-xs ${rmCur ? '' : 'btn-primary'} map-go-btn"
                data-dest="${esc(localVenue.id)}" data-room="${esc(selRoom.id)}" data-closed="${rmOpen ? '0' : '1'}"
                data-hours="${esc(selRoom.open_hours_label || localVenue.open_hours_label || '')}" data-label="${esc(localVenue.name + ' — ' + selRoom.name)}"
                ${rmCur ? 'disabled' : ''}>${esc(moveLabel)}</button>
            </div>
          </div>`;
      } else {
        const isOpen = localVenue.is_open !== false;
        const npcRow = venueNpcs.length
          ? `<div class="map-npc-row">${venueNpcs.map((n) => `<button type="button" class="map-npc-badge ${n.fog_hidden ? 'fog-peek' : ''}" data-rel="${esc(n.rel_path || `cast/${n.slug}.md`)}">${n.fog_hidden ? '👁 ' : ''}${esc(n.name)}${n.room ? `<span style="opacity:0.72;">· ${esc(n.room)}</span>` : ''}</button>`).join('')}</div>`
          : '';
        const showForce = pending && pending.destination === localVenue.id && !pending.room;
        const curRoomInVenue = isVenueCur && rooms.some((r) => r.is_current);
        const goDisabled = isVenueCur && !curRoomInVenue;
        inspectorHtml = `
          <div class="map-inspector" id="mapInspector">
            <div class="map-inspector-head">
              <span class="map-inspector-title">${esc(localVenue.name)}</span>
              ${localVenue.district ? `<span class="map-travel-badge">${esc(localVenue.district)}</span>` : ''}
              <span class="map-status-pill ${isOpen ? 'map-status-open' : 'map-status-closed'}" title="${esc(localVenue.open_hours_label || '')}">${isOpen ? 'Open' : 'Closed'}</span>
              <span class="map-travel-badge">${isVenueCur ? 'Here' : `${effVenueMins}m`}</span>
            </div>
            ${localVenue.description ? `<div class="map-inspector-desc">${esc(localVenue.description)}</div>` : ''}
            ${npcRow}
            ${showForce ? renderForceBar(localVenue.id, '', pending.message) : ''}
            <div class="map-inspector-actions">
              <button type="button" class="btn btn-xs ${goDisabled ? '' : 'btn-primary'} map-go-btn"
                data-dest="${esc(localVenue.id)}" data-room="" data-closed="${isOpen ? '0' : '1'}"
                data-hours="${esc(localVenue.open_hours_label || '')}" data-label="${esc(localVenue.name)}"
                ${goDisabled ? 'disabled' : ''}>${goDisabled ? 'Here' : 'Go Here'}</button>
              ${rooms.length ? `<span style="font-size:11px;color:var(--solid-muted);">Click a room pin to hop rooms</span>` : ''}
            </div>
          </div>`;
      }
    } else {
      // TIER 1: CITY OVERWORLD
      const fallback = computeCityFallbackLayout(grouped);
      const hasCityImg = Boolean(mapData.map_image_available && mapData.map_image_file);
      if (hasCityImg) {
        stageBgHtml = `
          <div id="mapCanvasLoading" class="map-canvas-loading">Loading city map...</div>
          <img id="mapCanvasImg" class="map-stage-img ${tod.cls}" style="display:none;" alt="${esc(scenarioTitle)} city map" />
          <div class="map-tod-wash ${tod.cls}"></div>`;
        needImageFetch = {
          file: mapData.map_image_file,
          mtime: mapData.map_image_mtime || 0,
          venueId: null,
        };
      } else {
        stageBgHtml = renderCityFallbackSvg(fallback.blocks, isLight);
      }

      pinsHtml = locations.map((loc) => {
        const fb = fallback.pinByVenue[loc.id] || { x: 0.5, y: 0.5 };
        const px = (loc.pin && typeof loc.pin.x === 'number') ? loc.pin.x : fb.x;
        const py = (loc.pin && typeof loc.pin.y === 'number') ? loc.pin.y : fb.y;
        const leftPct = Math.max(3, Math.min(97, px * 100));
        const topPct = Math.max(8, Math.min(92, py * 100));
        const cls = loc.is_current ? 'pin-current' : (loc.is_open === false ? 'pin-closed' : 'pin-open');
        const selCls = state.selectedMapVenueId === loc.id ? 'is-selected' : '';
        const dragCls = state.mapEditPins ? 'draggable' : '';
        const npcCount = Number(byLoc[loc.id]?.count || 0);
        const npcDot = npcCount > 0 ? `<span class="map-pin-count" title="${npcCount} visible NPC(s)">${npcCount}</span>` : '';
        const statusTxt = loc.is_current ? 'Current' : (loc.is_open === false ? 'Closed' : 'Open');
        const mins = Number(loc.effective_travel_minutes ?? loc.travel_minutes ?? mapData.default_travel_minutes ?? 15);
        const tip = `${loc.name} · ${statusTxt}${loc.is_current ? '' : ` · ${mins}m`}${npcCount ? ` · ${npcCount} present` : ''} (double-click for Local Map)`;
        return `
          <button type="button" class="map-pin ${cls} ${selCls} ${dragCls}" data-pin-kind="venue" data-pin-venue="${esc(loc.id)}" style="left:${leftPct.toFixed(2)}%;top:${topPct.toFixed(2)}%;" title="${esc(tip)}">
            <span class="map-pin-dot"></span>
            <span>${esc(loc.name)}</span>
            ${npcDot}
          </button>`;
      }).join('');

      const selVenue = state.selectedMapVenueId ? byId[state.selectedMapVenueId] : null;
      if (selVenue) {
        const isCur = Boolean(selVenue.is_current);
        const isOpen = selVenue.is_open !== false;
        const effMins = Number(selVenue.effective_travel_minutes ?? selVenue.travel_minutes ?? mapData.default_travel_minutes ?? 15);
        const rooms = Array.isArray(selVenue.rooms) ? selVenue.rooms : [];
        const curRoomInVenue = isCur && rooms.some((r) => r.is_current);
        const goDisabled = isCur && !curRoomInVenue;
        const venueNpcs = Array.isArray(byLoc[selVenue.id]?.npcs) ? byLoc[selVenue.id].npcs : [];
        const npcRow = venueNpcs.length
          ? `<div class="map-npc-row">${venueNpcs.map((n) => `<button type="button" class="map-npc-badge ${n.fog_hidden ? 'fog-peek' : ''}" data-rel="${esc(n.rel_path || `cast/${n.slug}.md`)}">${n.fog_hidden ? '👁 ' : ''}${esc(n.name)}${n.room ? `<span style="opacity:0.72;">· ${esc(n.room)}</span>` : ''}</button>`).join('')}</div>`
          : '';
        const showForce = pending && pending.destination === selVenue.id && !pending.room;
        inspectorHtml = `
          <div class="map-inspector" id="mapInspector">
            <div class="map-inspector-head">
              <span class="map-inspector-title">${esc(selVenue.name)}</span>
              ${selVenue.district ? `<span class="map-travel-badge">${esc(selVenue.district)}</span>` : ''}
              <span class="map-status-pill ${isOpen ? 'map-status-open' : 'map-status-closed'}" title="${esc(selVenue.open_hours_label || '')}">${isOpen ? 'Open' : 'Closed'}</span>
              <span class="map-travel-badge">${isCur ? 'Here' : `${effMins}m`}</span>
              <span class="spacer"></span>
              <button type="button" class="btn btn-xs btn-ghost" id="btnDismissInspector" title="Dismiss">✕</button>
            </div>
            ${selVenue.description ? `<div class="map-inspector-desc">${esc(selVenue.description)}</div>` : ''}
            ${npcRow}
            ${showForce ? renderForceBar(selVenue.id, '', pending.message) : ''}
            <div class="map-inspector-actions">
              <button type="button" class="btn btn-xs" id="btnInspectorLocalMap" data-local-venue="${esc(selVenue.id)}">🔍 Local Map${rooms.length ? ` (${rooms.length})` : ''}</button>
              <button type="button" class="btn btn-xs ${goDisabled ? '' : 'btn-primary'} map-go-btn"
                data-dest="${esc(selVenue.id)}" data-room="" data-closed="${isOpen ? '0' : '1'}"
                data-hours="${esc(selVenue.open_hours_label || '')}" data-label="${esc(selVenue.name)}"
                ${goDisabled ? 'disabled' : ''}>${goDisabled ? 'Here' : 'Go Here'}</button>
            </div>
          </div>`;
      }
    }

    // Empty Map Overlay (when zero locations mapped yet)
    const emptyOverlayHtml = (!locations.length && !state.mapQuickAdd)
      ? `
        <div class="map-empty-overlay">
          <div class="map-empty-card">
            <strong style="font-size:13px;">No locations mapped yet</strong>
            <div style="font-size:11.5px;color:var(--solid-muted);">Use <strong>⋯ → Edit Pins</strong> to click and add venues directly, or add venues via <code>upsert_location</code>.</div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;">
              <button type="button" class="btn btn-xs btn-primary" id="btnEmptyEditPins">✎ Start Pinning</button>
              ${state.canSendMessage ? '<button type="button" class="btn btn-xs" id="btnEmptyGenCity">✨ City Map</button>' : ''}
            </div>
          </div>
        </div>`
      : '';

    // Inline Quick-Add Popover (when user clicks empty canvas in Edit Pins mode)
    let quickAddHtml = '';
    if (state.mapEditPins && state.mapQuickAdd) {
      const qa = state.mapQuickAdd;
      const leftPct = Math.max(8, Math.min(62, qa.x * 100));
      const topPct = Math.max(14, Math.min(58, qa.y * 100));
      const isAddingRoom = Boolean(qa.venueId);
      const targetVenueName = isAddingRoom ? (byId[qa.venueId]?.name || qa.venueId) : '';
      quickAddHtml = `
        <div class="map-quickadd-pop" id="mapQuickAddPop" style="left:${leftPct.toFixed(1)}%;top:${topPct.toFixed(1)}%;">
          <div class="popover-head">
            <span>${isAddingRoom ? `Add Room in ${esc(targetVenueName)}` : 'Add Venue Here'}</span>
            <button type="button" class="btn btn-xs btn-ghost" id="btnQaCancel">✕</button>
          </div>
          <input id="qaName" placeholder="${isAddingRoom ? 'Room name (e.g. Kitchen)' : 'Venue name (e.g. Harbor Cafe)'}" />
          ${isAddingRoom
            ? '<input id="qaDesc" placeholder="Short description (optional)" />'
            : '<input id="qaDistrict" placeholder="District (e.g. Downtown)" /><input id="qaHours" placeholder="Open hours (default 24/7)" />'}
          <div style="display:flex;justify-content:flex-end;gap:5px;">
            <button type="button" class="btn btn-xs" id="btnQaCancel2">Cancel</button>
            <button type="button" class="btn btn-xs btn-primary" id="btnQaSave">Add Pin</button>
          </div>
        </div>`;
    }

    // Slide-Over Grouped List Drawer (☰ List)
    const listDistrictsHtml = grouped.length
      ? grouped.map((grp) => {
          const cardsHtml = (grp.locations || []).map((loc) => {
            const isCur = Boolean(loc.is_current);
            const isOpen = loc.is_open !== false;
            const effMins = Number(loc.effective_travel_minutes ?? loc.travel_minutes ?? mapData.default_travel_minutes ?? 15);
            const rooms = Array.isArray(loc.rooms) ? loc.rooms : [];
            const curRoomInVenue = isCur && rooms.some((r) => r.is_current);
            const venueGoDisabled = isCur && !curRoomInVenue;
            const venueNpcs = Array.isArray(byLoc[loc.id]?.npcs) ? byLoc[loc.id].npcs : [];
            const npcBadgesHtml = venueNpcs.length
              ? `<div class="map-npc-row">${venueNpcs.map((n) => `<button type="button" class="map-npc-badge ${n.fog_hidden ? 'fog-peek' : ''}" data-rel="${esc(n.rel_path || `cast/${n.slug}.md`)}">${n.fog_hidden ? '👁 ' : ''}${esc(n.name)}${n.room ? `<span style="opacity:0.7;">· ${esc(n.room)}</span>` : ''}</button>`).join('')}</div>`
              : '';
            const showVenueForce = pending && pending.destination === loc.id && !pending.room;
            const roomsHtml = rooms.length
              ? `<div class="map-rooms">${rooms.map((rm) => {
                  const rmCur = Boolean(rm.is_current);
                  const rmOpen = rm.is_open !== false;
                  const rmMins = Number(rm.effective_travel_minutes ?? (isCur ? (mapData.room_hop_minutes || 0) : effMins));
                  const showRoomForce = pending && pending.destination === loc.id && pending.room === rm.id;
                  return `
                    <div class="map-room-row ${rmCur ? 'is-current' : ''}">
                      <span style="font-weight:600;">${esc(rm.name)}</span>
                      ${!rmOpen ? '<span class="map-status-pill map-status-closed">Closed</span>' : ''}
                      <span class="map-travel-badge">${rmCur ? 'Here' : `${rmMins}m`}</span>
                      <span class="spacer"></span>
                      <button type="button" class="btn btn-xs ${rmCur ? '' : 'btn-primary'} map-go-btn"
                        data-dest="${esc(loc.id)}" data-room="${esc(rm.id)}" data-closed="${rmOpen ? '0' : '1'}"
                        data-hours="${esc(rm.open_hours_label || loc.open_hours_label || '')}" data-label="${esc(loc.name + ' — ' + rm.name)}"
                        ${rmCur ? 'disabled' : ''}>${rmCur ? 'Here' : 'Go Here'}</button>
                    </div>
                    ${showRoomForce ? renderForceBar(loc.id, rm.id, pending.message) : ''}`;
                }).join('')}</div>`
              : '';
            return `
              <div class="map-venue-card ${isCur ? 'is-current' : ''} ${state.selectedMapVenueId === loc.id ? 'is-selected' : ''}" data-venue-id="${esc(loc.id)}">
                <div class="map-venue-head">
                  <span class="map-venue-name">${esc(loc.name)}</span>
                  <span class="map-status-pill ${isOpen ? 'map-status-open' : 'map-status-closed'}">${isOpen ? 'Open' : 'Closed'}</span>
                  <span class="map-travel-badge">${isCur ? 'Here' : `${effMins}m`}</span>
                  <span class="spacer"></span>
                  <button type="button" class="btn btn-xs map-list-local-btn" data-local-venue="${esc(loc.id)}" title="Open Local Floorplan">🔍</button>
                  <button type="button" class="btn btn-xs ${venueGoDisabled ? '' : 'btn-primary'} map-go-btn"
                    data-dest="${esc(loc.id)}" data-room="" data-closed="${isOpen ? '0' : '1'}"
                    data-hours="${esc(loc.open_hours_label || '')}" data-label="${esc(loc.name)}"
                    ${venueGoDisabled ? 'disabled' : ''}>${venueGoDisabled ? 'Here' : 'Go Here'}</button>
                </div>
                ${loc.description ? `<div class="map-venue-desc">${esc(loc.description)}</div>` : ''}
                ${npcBadgesHtml}
                ${showVenueForce ? renderForceBar(loc.id, '', pending.message) : ''}
                ${roomsHtml}
              </div>`;
          }).join('');
          return `
            <div class="map-district">
              <div class="map-district-head"><span>${esc(grp.district)}</span><span>${(grp.locations || []).length}</span></div>
              ${cardsHtml}
            </div>`;
        }).join('')
      : '<div style="font-size:11.5px;color:var(--solid-muted);padding:12px;">No locations mapped yet.</div>';

    const zoomCtlHtml = `
      <div class="map-zoom-ctl" id="mapZoomCtl">
        <button type="button" id="btnMapZoomIn" class="map-zoom-btn" title="Zoom in">+</button>
        <button type="button" id="btnMapZoomOut" class="map-zoom-btn" title="Zoom out">−</button>
        <button type="button" id="btnMapZoomFit" class="map-zoom-btn" title="Fit entire map in view">⤢</button>
      </div>`;

    panel.innerHTML = `
      <div class="map-viewport ${state.mapEditPins ? 'edit-pins-active' : ''}" id="mapViewport">
        <div class="map-stage ${state.mapEditPins ? 'edit-pins-active' : ''}" id="mapStage">
          ${stageBgHtml}
          <div class="map-pins-layer" id="mapPinsLayer">${pinsHtml}</div>
          ${emptyOverlayHtml}
          ${quickAddHtml}
        </div>
        ${floatTlHtml}
        ${floatTrHtml}
        ${zoomCtlHtml}
        ${inspectorHtml}
        <aside class="map-list-drawer ${state.mapListOpen ? 'open' : ''}" id="mapListDrawer">
          <div class="map-list-head">
            <strong style="font-size:12.5px;">Locations &amp; Rooms</strong>
            <button type="button" class="btn btn-xs btn-ghost" id="btnCloseMapList">✕</button>
          </div>
          <div class="map-list-body">${listDistrictsHtml}</div>
        </aside>
      </div>`;

    // Pan & Zoom camera initialization (natural aspect-locked stage)
    const viewportEl = $('mapViewport');
    const stageEl = $('mapStage');
    const camKey = getMapCameraKey(active.slug, isLocal, localVenue);
    const aspectCacheKey = needImageFetch
      ? `${active.slug}::${needImageFetch.file}::${needImageFetch.mtime || 0}`
      : null;
    const defaultAspect = (aspectCacheKey && state.mapAspectCache[aspectCacheKey])
      ? state.mapAspectCache[aspectCacheKey]
      : (needImageFetch ? (16 / 9) : (isLocal ? (16 / 10) : (16 / 9)));
    const cam = getOrCreateMapCamera(camKey, defaultAspect);
    if (aspectCacheKey && state.mapAspectCache[aspectCacheKey]) {
      cam.aspect = state.mapAspectCache[aspectCacheKey];
    }

    // Focus pin for initial centering: current venue/room > selected > center
    let focusPin = { x: 0.5, y: 0.5 };
    if (isLocal && localVenue) {
      const roomsList = Array.isArray(localVenue.rooms) ? localVenue.rooms : [];
      const curRm = roomsList.find((r) => r.is_current) || roomsList.find((r) => r.id === state.selectedMapRoomId);
      if (curRm && curRm.pin && Number.isFinite(Number(curRm.pin.x))) {
        focusPin = { x: Number(curRm.pin.x), y: Number(curRm.pin.y) };
      }
    } else {
      const curLoc = locations.find((l) => l.is_current) || locations.find((l) => l.id === state.selectedMapVenueId);
      if (curLoc && curLoc.pin && Number.isFinite(Number(curLoc.pin.x))) {
        focusPin = { x: Number(curLoc.pin.x), y: Number(curLoc.pin.y) };
      }
    }

    applyMapCamera(stageEl, viewportEl, cam, focusPin);

    if (state.mapResizeObserver) {
      try { state.mapResizeObserver.disconnect(); } catch {}
      state.mapResizeObserver = null;
    }
    if (typeof ResizeObserver !== 'undefined' && viewportEl && stageEl) {
      const ro = new ResizeObserver(() => {
        applyMapCamera(stageEl, viewportEl, cam, focusPin);
      });
      ro.observe(viewportEl);
      state.mapResizeObserver = ro;
    }

    // Zoom buttons (+ / - / Fit-Fill toggle)
    $('btnMapZoomIn')?.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!viewportEl || !stageEl) return;
      zoomMapCameraAt(stageEl, viewportEl, cam, (cam.scale || 1) * 1.3, viewportEl.clientWidth / 2, viewportEl.clientHeight / 2);
    });
    $('btnMapZoomOut')?.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!viewportEl || !stageEl) return;
      zoomMapCameraAt(stageEl, viewportEl, cam, (cam.scale || 1) / 1.3, viewportEl.clientWidth / 2, viewportEl.clientHeight / 2);
    });
    $('btnMapZoomFit')?.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!viewportEl || !stageEl) return;
      const vpW = viewportEl.clientWidth;
      const vpH = viewportEl.clientHeight;
      if (vpW < 10 || vpH < 10) return;
      const box = computeMapBaseBox(vpW, vpH, cam.aspect);
      const isCurrentlyFit = Math.abs(cam.scale - box.fitScale) < 0.025 && box.fitScale < 0.98;
      if (isCurrentlyFit) {
        cam.fitMode = false;
        cam.scale = 1;
        cam.tx = (vpW / 2) - (focusPin.x * box.baseW * cam.scale);
        cam.ty = (vpH / 2) - (focusPin.y * box.baseH * cam.scale);
      } else {
        cam.fitMode = true;
        cam.scale = box.fitScale;
      }
      applyMapCamera(stageEl, viewportEl, cam, focusPin);
    });

    // Pointer drag-to-pan across wide/large maps
    if (viewportEl && stageEl) {
      let panStart = null;
      let panMoved = false;
      viewportEl.addEventListener('pointerdown', (e) => {
        if (e.button !== 0) return;
        if (state.isDraggingPin) return;
        if (e.target.closest('.map-pin, .map-float-tl, .map-float-tr, .map-zoom-ctl, .map-inspector, .map-list-drawer, .map-quickadd-pop, .map-empty-card')) return;
        panStart = { x: e.clientX, y: e.clientY, tx: cam.tx, ty: cam.ty, pointerId: e.pointerId };
        panMoved = false;
      });
      viewportEl.addEventListener('pointermove', (e) => {
        if (!panStart || state.isDraggingPin) return;
        const dx = e.clientX - panStart.x;
        const dy = e.clientY - panStart.y;
        if (!panMoved && Math.hypot(dx, dy) > 5) {
          panMoved = true;
          state.isPanningMap = true;
          viewportEl.classList.add('is-panning');
          try { viewportEl.setPointerCapture(panStart.pointerId); } catch {}
        }
        if (!panMoved) return;
        cam.fitMode = false;
        cam.tx = panStart.tx + dx;
        cam.ty = panStart.ty + dy;
        applyMapCamera(stageEl, viewportEl, cam, null);
      });
      const finishPan = (e) => {
        if (!panStart) return;
        const pid = panStart.pointerId;
        const didMove = panMoved;
        panStart = null;
        panMoved = false;
        state.isPanningMap = false;
        viewportEl.classList.remove('is-panning');
        if (didMove) {
          state.suppressStageClickUntil = Date.now() + 220;
          try { viewportEl.releasePointerCapture(pid); } catch {}
        }
      };
      viewportEl.addEventListener('pointerup', finishPan);
      viewportEl.addEventListener('pointercancel', finishPan);

      // Trackpad two-finger scroll pan + pinch/Cmd-wheel zoom
      viewportEl.addEventListener('wheel', (e) => {
        if (e.target.closest('.map-list-drawer, .map-menu-popover, .map-quickadd-pop')) return;
        e.preventDefault();
        const rect = viewportEl.getBoundingClientRect();
        const vpW = viewportEl.clientWidth;
        const vpH = viewportEl.clientHeight;
        if (vpW < 10 || vpH < 10) return;
        const box = computeMapBaseBox(vpW, vpH, cam.aspect);
        const sw = box.baseW * cam.scale;
        const sh = box.baseH * cam.scale;
        if (e.ctrlKey || e.metaKey) {
          const factor = Math.exp(-e.deltaY * 0.008);
          zoomMapCameraAt(stageEl, viewportEl, cam, cam.scale * factor, e.clientX - rect.left, e.clientY - rect.top);
          return;
        }
        const overflowsX = sw > vpW + 1;
        const overflowsY = sh > vpH + 1;
        if (overflowsX || overflowsY) {
          cam.fitMode = false;
          if (Math.abs(e.deltaX) > 0.5 || overflowsY) {
            cam.tx -= e.deltaX;
            cam.ty -= e.deltaY;
          } else if (overflowsX) {
            // Vertical scroll wheel glides smoothly across wide horizontal maps
            cam.tx -= e.deltaY;
          }
          applyMapCamera(stageEl, viewportEl, cam, null);
        } else {
          // Already fit inside viewport: gentle scroll-to-zoom at cursor
          const factor = e.deltaY < 0 ? 1.12 : (1 / 1.12);
          zoomMapCameraAt(stageEl, viewportEl, cam, cam.scale * factor, e.clientX - rect.left, e.clientY - rect.top);
        }
      }, { passive: false });
    }

    // Fetch City or Local Map image (synchronous if cached, async otherwise)
    if (needImageFetch && state.activeTab === 'map') {
      const slug = active.slug;
      const reqInfo = needImageFetch;
      const scope = reqInfo.venueId ? `venue:${reqInfo.venueId}` : 'world';
      const cacheKey = `${slug}::${scope}::${reqInfo.file}::${reqInfo.mtime || 0}`;
      const applyImgUri = (uri) => {
        const imgEl = $('mapCanvasImg');
        const loadEl = $('mapCanvasLoading');
        if (!imgEl || !loadEl || state.scenario !== slug) return;
        if (reqInfo.venueId && state.activeLocalVenueId !== reqInfo.venueId) return;
        if (!reqInfo.venueId && state.mapView !== 'city') return;
        if (uri) {
          const syncNaturalAspect = () => {
            if (imgEl.naturalWidth > 0 && imgEl.naturalHeight > 0) {
              const natAspect = imgEl.naturalWidth / imgEl.naturalHeight;
              if (aspectCacheKey) state.mapAspectCache[aspectCacheKey] = natAspect;
              const prevAspect = cam.aspect;
              cam.aspect = natAspect;
              if (Math.abs(natAspect - prevAspect) > 0.01 && !cam.fitMode) {
                cam.initialized = false;
              }
              applyMapCamera(stageEl, viewportEl, cam, focusPin);
            }
          };
          imgEl.onload = syncNaturalAspect;
          imgEl.src = uri;
          imgEl.style.display = 'block';
          loadEl.style.display = 'none';
          if (imgEl.complete && imgEl.naturalWidth > 0) syncNaturalAspect();
        } else {
          loadEl.textContent = 'Map image unavailable.';
        }
      };
      if (state.mapImageCache[cacheKey]) {
        applyImgUri(state.mapImageCache[cacheKey]);
      } else {
        fetchMapImageUri(slug, reqInfo.file, reqInfo.mtime, reqInfo.venueId).then(applyImgUri);
      }
    }

    // Floating control bindings
    $('btnMapBackCity')?.addEventListener('click', (e) => { e.stopPropagation(); exitLocalMap(); });
    $('btnMapBackStory')?.addEventListener('click', (e) => { e.stopPropagation(); state.mapMenuOpen = false; setTab('story'); });
    $('btnGmPeek')?.addEventListener('click', async (e) => {
      e.stopPropagation();
      state.gmReveal = !state.gmReveal;
      await refreshDashboard();
      showToast(state.gmReveal ? 'GM Peek ON (showing all NPCs)' : 'GM Peek OFF (Fog of War restored)');
    });
    $('btnMapListToggle')?.addEventListener('click', (e) => {
      e.stopPropagation();
      state.mapListOpen = !state.mapListOpen;
      state.mapMenuOpen = false;
      renderMap();
    });
    $('btnCloseMapList')?.addEventListener('click', (e) => {
      e.stopPropagation();
      state.mapListOpen = false;
      renderMap();
    });
    $('btnMapMenu')?.addEventListener('click', (e) => {
      e.stopPropagation();
      state.mapMenuOpen = !state.mapMenuOpen;
      renderMap();
    });
    $('btnMapEditPinsToggle')?.addEventListener('click', (e) => {
      e.stopPropagation();
      state.mapEditPins = !state.mapEditPins;
      state.mapMenuOpen = false;
      state.mapQuickAdd = null;
      renderMap();
      showToast(state.mapEditPins ? 'Edit Pins ON — drag pins or click map to add' : 'Edit Pins OFF');
    });
    $('btnMapDonePins')?.addEventListener('click', (e) => {
      e.stopPropagation();
      state.mapEditPins = false;
      state.mapQuickAdd = null;
      renderMap();
      showToast('Finished editing pins');
    });
    $('btnEmptyEditPins')?.addEventListener('click', (e) => {
      e.stopPropagation();
      state.mapEditPins = true;
      renderMap();
      showToast('Click anywhere on the map to add your first venue');
    });
    $('btnEmptyGenCity')?.addEventListener('click', (e) => { e.stopPropagation(); requestCityMap(); });
    $('btnGenCityMap')?.addEventListener('click', (e) => { e.stopPropagation(); requestCityMap(); });
    $('btnGenLocalMap')?.addEventListener('click', (e) => { e.stopPropagation(); if (artTargetVenue) requestLocalMap(artTargetVenue); });
    $('btnDismissInspector')?.addEventListener('click', (e) => {
      e.stopPropagation();
      if (isLocal) state.selectedMapRoomId = null;
      else state.selectedMapVenueId = null;
      state.pendingForceTravel = null;
      renderMap();
    });
    $('btnInspectorLocalMap')?.addEventListener('click', (e) => {
      e.stopPropagation();
      enterLocalMap(e.currentTarget.dataset.localVenue);
    });
    panel.querySelectorAll('.map-list-local-btn').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        enterLocalMap(btn.dataset.localVenue);
      });
    });

    // Blueprint SVG room clicks
    panel.querySelectorAll('.bp-room-hit').forEach((g) => {
      g.addEventListener('click', (e) => {
        if (state.mapEditPins) return;
        e.stopPropagation();
        state.selectedMapRoomId = g.dataset.blueprintRoom;
        state.pendingForceTravel = null;
        renderMap();
      });
    });

    // Stage background click (dismiss inspector/menu OR open Quick-Add in Edit Pins mode)
    if (stageEl) {
      stageEl.addEventListener('click', (e) => {
        if (Date.now() < state.suppressStageClickUntil) return;
        if (e.target.closest('.map-pin, .map-quickadd-pop, .map-empty-card')) return;
        if (state.mapMenuOpen) {
          state.mapMenuOpen = false;
          renderMap();
          return;
        }
        if (state.mapEditPins) {
          const rect = stageEl.getBoundingClientRect();
          if (rect.width > 0 && rect.height > 0) {
            const x = Math.max(0.03, Math.min(0.97, (e.clientX - rect.left) / rect.width));
            const y = Math.max(0.06, Math.min(0.94, (e.clientY - rect.top) / rect.height));
            state.mapQuickAdd = { x, y, venueId: isLocal ? localVenue.id : null };
            renderMap();
            setTimeout(() => $('qaName')?.focus(), 0);
          }
          return;
        }
        if (isLocal && state.selectedMapRoomId) {
          state.selectedMapRoomId = null;
          state.pendingForceTravel = null;
          renderMap();
        } else if (!isLocal && state.selectedMapVenueId) {
          state.selectedMapVenueId = null;
          state.pendingForceTravel = null;
          renderMap();
        }
      });
    }

    // Quick-Add Popover bindings
    if (state.mapQuickAdd) {
      const cancelQa = (e) => { e.stopPropagation(); state.mapQuickAdd = null; renderMap(); };
      $('btnQaCancel')?.addEventListener('click', cancelQa);
      $('btnQaCancel2')?.addEventListener('click', cancelQa);
      const submitQa = async (e) => {
        if (e) e.stopPropagation();
        const nameVal = $('qaName')?.value?.trim();
        if (!nameVal || !state.scenario) return;
        const qa = state.mapQuickAdd;
        const saveBtn = $('btnQaSave');
        if (saveBtn) saveBtn.disabled = true;
        try {
          const args = {
            scenario: state.scenario,
            name: nameVal,
            pin_x: Number(qa.x.toFixed(4)),
            pin_y: Number(qa.y.toFixed(4)),
            gm_reveal: Boolean(state.gmReveal),
          };
          if (qa.venueId) {
            args.venue_id = qa.venueId;
            const dVal = $('qaDesc')?.value?.trim();
            if (dVal) args.description = dVal;
          } else {
            const distVal = $('qaDistrict')?.value?.trim();
            const hrsVal = $('qaHours')?.value?.trim();
            if (distVal) args.district = distVal;
            if (hrsVal) args.open_hours = hrsVal;
          }
          const res = await callTool('ui_quick_add_map_entry', args);
          if (res?.ok && state.data?.active) {
            if (res.sim) state.data.active.sim = res.sim;
            state.lastSnapshotKey = computeSnapshotKey(state.data);
            state.mapQuickAdd = null;
            if (res.kind === 'venue' && res.location?.id) state.selectedMapVenueId = res.location.id;
            if (res.kind === 'room' && res.room?.id) state.selectedMapRoomId = res.room.id;
            renderMap();
            showToast(`Added ${res.kind === 'room' ? 'room' : 'venue'}: ${nameVal}`);
          }
        } finally {
          if (saveBtn) saveBtn.disabled = false;
        }
      };
      $('btnQaSave')?.addEventListener('click', submitQa);
      $('qaName')?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); submitQa(); }
      });
    }

    // Pin clicks, double-clicks, and smooth pointer-drag in Edit Pins mode
    panel.querySelectorAll('.map-pin').forEach((pin) => {
      const kind = pin.dataset.pinKind;
      const vid = pin.dataset.pinVenue;
      const rid = pin.dataset.pinRoom || null;

      if (state.mapEditPins && stageEl) {
        let dragStart = null;
        let moved = false;
        let lastCoords = null;
        pin.addEventListener('pointerdown', (e) => {
          if (e.button !== 0) return;
          e.stopPropagation();
          dragStart = { x: e.clientX, y: e.clientY };
          moved = false;
          lastCoords = null;
          state.isDraggingPin = true;
          pin.classList.add('dragging');
          try { pin.setPointerCapture(e.pointerId); } catch {}
        });
        pin.addEventListener('pointermove', (e) => {
          if (!dragStart) return;
          const dx = e.clientX - dragStart.x;
          const dy = e.clientY - dragStart.y;
          if (!moved && Math.hypot(dx, dy) > 4) moved = true;
          if (!moved) return;
          const rect = stageEl.getBoundingClientRect();
          if (rect.width <= 0 || rect.height <= 0) return;
          const nx = Math.max(0.02, Math.min(0.98, (e.clientX - rect.left) / rect.width));
          const ny = Math.max(0.04, Math.min(0.96, (e.clientY - rect.top) / rect.height));
          lastCoords = { x: Number(nx.toFixed(4)), y: Number(ny.toFixed(4)) };
          pin.style.left = `${(nx * 100).toFixed(2)}%`;
          pin.style.top = `${(ny * 100).toFixed(2)}%`;
        });
        const finishDrag = async (e) => {
          if (!dragStart) return;
          dragStart = null;
          state.isDraggingPin = false;
          pin.classList.remove('dragging');
          try { pin.releasePointerCapture(e.pointerId); } catch {}
          if (moved && lastCoords && state.scenario) {
            const payload = kind === 'room'
              ? { scenario: state.scenario, venue_id: vid, room_pins: { [rid]: lastCoords }, gm_reveal: Boolean(state.gmReveal) }
              : { scenario: state.scenario, venue_pins: { [vid]: lastCoords }, gm_reveal: Boolean(state.gmReveal) };
            const res = await callTool('ui_update_map_pins', payload);
            if (res?.ok && state.data?.active) {
              if (res.sim) state.data.active.sim = res.sim;
              state.lastSnapshotKey = computeSnapshotKey(state.data);
              showToast(`Saved pin (${Math.round(lastCoords.x * 100)}%, ${Math.round(lastCoords.y * 100)}%)`);
              renderMap();
            }
          }
        };
        pin.addEventListener('pointerup', finishDrag);
        pin.addEventListener('pointercancel', finishDrag);
      } else {
        pin.addEventListener('click', (e) => {
          e.stopPropagation();
          state.mapMenuOpen = false;
          state.pendingForceTravel = null;
          if (kind === 'room') {
            state.selectedMapRoomId = rid;
          } else {
            state.selectedMapVenueId = vid;
          }
          renderMap();
        });
        if (kind === 'venue') {
          pin.addEventListener('dblclick', (e) => {
            e.stopPropagation();
            enterLocalMap(vid);
          });
        }
      }
    });

    // NPC badges -> open Cast card in Lore drawer
    panel.querySelectorAll('.map-npc-badge').forEach((b) => {
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        if (b.dataset.rel) {
          setDrawer('lore');
          openEntryOverlay(b.dataset.rel);
        }
      });
    });

    // Travel & Force Travel bindings
    panel.querySelectorAll('.map-go-btn').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        if (btn.disabled) return;
        const destId = btn.dataset.dest;
        const roomId = btn.dataset.room || null;
        const isClosed = btn.dataset.closed === '1';
        if (isClosed) {
          const hrs = btn.dataset.hours ? ` (Open: ${btn.dataset.hours})` : '';
          state.pendingForceTravel = {
            destination: destId,
            room: roomId,
            message: `${btn.dataset.label || destId} is currently closed${hrs}. Travel anyway?`,
          };
          renderMap();
          return;
        }
        btn.disabled = true;
        try {
          await travelToDestination(destId, roomId, false);
        } finally {
          btn.disabled = false;
        }
      });
    });

    panel.querySelectorAll('.map-force-confirm').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        if (btn.disabled) return;
        btn.disabled = true;
        try {
          await travelToDestination(btn.dataset.dest, btn.dataset.room || null, true);
        } finally {
          btn.disabled = false;
        }
      });
    });
    panel.querySelectorAll('.map-force-cancel').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        state.pendingForceTravel = null;
        renderMap();
      });
    });
  }

