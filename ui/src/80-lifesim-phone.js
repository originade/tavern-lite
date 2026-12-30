  // --- Life-Sim Phone Drawer (#8) ---
  function setPhoneOpen(isOpen) {
    const phone = state.data?.active?.sim?.phone;
    const canOpen = Boolean(isOpen && phone && phone.enabled);
    state.phoneOpen = canOpen;
    if (canOpen && state.openDrawer) {
      setDrawer(null);
    }
    const overlay = $('phoneDrawerOverlay');
    if (overlay) overlay.classList.toggle('open', canOpen);
    const trigger = $('btnPhone');
    if (trigger) trigger.classList.toggle('active', canOpen);
    if (canOpen) {
      renderPhoneDrawer();
      /* --- Life-Sim Phone Feed (#10) --- */
      if (state.phoneTab === 'feed') markPhoneFeedSeenIfNeeded();
    }
  }

  function setPhoneTab(tabName) {
    if (!['contacts', 'messages', 'bank', 'calendar', 'feed'].includes(tabName)) return;
    state.phoneTab = tabName;
    if (tabName !== 'messages') {
      state.phoneNewTextPickerOpen = false;
    }
    renderPhoneDrawer();
    /* --- Life-Sim Phone Feed (#10) --- */
    if (state.phoneOpen && tabName === 'feed') markPhoneFeedSeenIfNeeded();
  }

  function formatPhoneDueBadge(bill) {
    if (bill.paid) return 'Paid';
    if (bill.overdue) {
      const d = Number(bill.days_overdue || 0);
      return d > 0 ? `Overdue ${d}d` : 'Overdue';
    }
    if (bill.due_today || bill.days_until_due === 0) return 'Due today';
    if (bill.days_until_due !== null && bill.days_until_due !== undefined) {
      return `In ${bill.days_until_due}d`;
    }
    return bill.due_date || '';
  }

  function renderPhoneContactsHtml(phone) {
    const contacts = Array.isArray(phone.contacts) ? phone.contacts : [];
    const q = String(state.phoneContactQuery || '').trim().toLowerCase();
    const filtered = q
      ? contacts.filter((c) => {
          const hay = [
            c.name,
            c.slug,
            c.role,
            c.relationship_to_pc,
            c.whereabouts,
            c.whereabouts_activity,
            c.friendship_tier,
            c.romance_tier,
          ].filter(Boolean).join(' ').toLowerCase();
          return hay.includes(q);
        })
      : contacts;

    const searchHtml = `<input id="phoneContactSearch" class="phone-search" type="search" value="${esc(state.phoneContactQuery || '')}" placeholder="Filter contacts by name, role, location..." />`;
    if (!contacts.length) {
      return `${searchHtml}<div class="phone-empty">No active NPC contacts in cast/ yet.</div>`;
    }
    if (!filtered.length) {
      return `${searchHtml}<div class="phone-empty">No contacts match “${esc(state.phoneContactQuery)}”.</div>`;
    }

    const active = state.data?.active;
    const castReg = buildCastRegistry(active?.overview?.cast || []);
    const showRel = phone.submodules?.relationships !== false;

    const cardsHtml = filtered.map((c) => {
      const cColor = castReg.bySlug[c.slug]?.color || '#7cc4fa';
      const roleBits = [c.role, c.relationship_to_pc].filter(Boolean);
      const roleLine = roleBits.length ? `<div class="phone-contact-role">${esc(roleBits.join(' · '))}</div>` : '';

      const wStatus = c.whereabouts_status || 'unknown';
      const wClass = wStatus === 'here'
        ? 'status-here'
        : (wStatus === 'gm_revealed' ? 'status-gm' : (wStatus === 'known' ? 'status-known' : ''));
      const wIcon = wStatus === 'here' ? '📍' : (wStatus === 'gm_revealed' ? '👁' : (wStatus === 'known' ? '📍' : '◌'));
      const wText = wStatus === 'here'
        ? `Here · ${c.whereabouts}${c.whereabouts_activity ? ` (${c.whereabouts_activity})` : ''}`
        : (c.whereabouts_known
          ? `${c.whereabouts}${c.whereabouts_activity ? ` · ${c.whereabouts_activity}` : ''}`
          : (c.whereabouts || 'Whereabouts unknown'));

      const relHtml = (showRel && hasRelationshipData(c)) ? renderRelationshipBarsHtml(c, false) : '';
      const lastContactHtml = (showRel && c.last_contact_date)
        ? `<div class="phone-contact-last">Last contact: <strong>${esc(String(c.last_contact_date).slice(0, 10))}</strong></div>`
        : '';

      return `
        <div class="phone-card phone-contact-card" data-phone-rel="${esc(c.rel_path)}" title="Open ${esc(c.name)}'s cast card">
          <div class="phone-contact-top">
            <span class="phone-avatar" data-phone-slug="${esc(c.slug)}" data-has-portrait="${c.portrait_available ? '1' : '0'}" style="background:${cColor};">${esc(c.avatar_initial || '?')}</span>
            <div class="phone-contact-info">
              <div class="phone-contact-name">${esc(c.name)}</div>
              ${roleLine}
            </div>
            <button type="button" class="phone-contact-text-btn" data-phone-text-npc="${esc(c.slug)}" title="Text ${esc(c.name)}">💬 Text</button>
          </div>
          <div class="phone-whereabouts ${wClass}" title="${esc(wText)}">
            <span>${wIcon} ${esc(wText)}</span>
          </div>
          ${relHtml}
          ${lastContactHtml}
        </div>`;
    }).join('');

    return `${searchHtml}${cardsHtml}`;
  }

  function renderPhoneBankHtml(phone) {
    const bank = phone.bank || {};
    if (!bank.enabled) {
      return '<div class="phone-empty">Economy module is disabled for this scenario. Enable <strong>Economy &amp; Shifts</strong> in Director → Life-Sim to use Bank &amp; Bills.</div>';
    }
    const cur = bank.currency || '$';
    const cashVal = Number(bank.cash || 0);
    const cashFmt = bank.cash_formatted || `${cashVal < 0 ? '-' : ''}${cur}${Math.abs(cashVal)}`;
    const overdueCount = (bank.overdue_bills || []).length;
    const bills = Array.isArray(bank.bills) ? bank.bills : [];
    const txs = Array.isArray(bank.transactions) ? bank.transactions : [];

    const balanceHtml = `
      <div class="phone-bank-balance">
        <div class="phone-bank-lbl">Available Cash</div>
        <div class="phone-bank-amt ${cashVal < 0 ? 'is-negative' : ''}">${esc(cashFmt)}</div>
        ${overdueCount > 0 ? `<div style="margin-top:4px;"><span class="phone-pill flag-overdue">${overdueCount} Overdue Bill${overdueCount === 1 ? '' : 's'}</span></div>` : ''}
      </div>`;

    const billsHtml = bills.length
      ? bills.map((b) => {
          const rowCls = b.paid ? 'is-paid' : (b.overdue ? 'is-overdue' : (b.due_today ? 'is-due' : ''));
          const statusLbl = formatPhoneDueBadge(b);
          const recLbl = b.recurrence && b.recurrence !== 'once' ? b.recurrence : 'one-time';
          const canPay = !b.paid;
          return `
            <div class="phone-bill-row ${rowCls}">
              <div class="phone-bill-main">
                <div class="phone-bill-name">${esc(b.name)}</div>
                <div class="phone-bill-meta">
                  <span>${esc(b.due_date || '')}</span>
                  <span>·</span>
                  <span>${esc(statusLbl)}</span>
                  <span>·</span>
                  <span>${esc(recLbl)}</span>
                </div>
              </div>
              <div class="phone-bill-right">
                <span class="phone-bill-amt">${esc(b.amount_formatted || '')}</span>
                ${canPay
                  ? `<button type="button" class="btn btn-xs btn-primary phone-pay-btn" data-phone-bill="${esc(b.id)}">Pay</button>`
                  : '<span class="phone-pill">Paid</span>'}
              </div>
            </div>`;
        }).join('')
      : '<div class="phone-empty">No bills scheduled.</div>';

    const txsHtml = txs.length
      ? txs.map((tx) => {
          const pos = Number(tx.amount || 0) >= 0;
          const stamp = [tx.date, tx.time].filter(Boolean).join(' ');
          return `
            <div class="phone-tx-row">
              <div class="phone-tx-main">
                <div class="phone-tx-memo">${esc(tx.memo || tx.category || 'Transaction')}</div>
                <div class="phone-tx-meta">
                  <span>${esc(tx.category || 'misc')}</span>
                  ${stamp ? `<span>· ${esc(stamp)}</span>` : ''}
                </div>
              </div>
              <div class="phone-tx-right">
                <span class="phone-tx-amt ${pos ? 'pos' : 'neg'}">${esc(tx.amount_formatted || '')}</span>
                <span class="phone-tx-bal">Bal ${esc(tx.balance_after_formatted || '')}</span>
              </div>
            </div>`;
        }).join('')
      : '<div class="phone-empty">No transactions recorded yet.</div>';

    return `
      ${balanceHtml}
      <div class="phone-section-hd"><span>Bills &amp; Deadlines</span><span>${bills.filter((b) => !b.paid).length} unpaid</span></div>
      ${billsHtml}
      <div class="phone-section-hd"><span>Recent Transactions</span><span>${bank.total_transactions || txs.length}</span></div>
      ${txsHtml}`;
  }

  function renderPhoneCalendarHtml(phone) {
    const items = Array.isArray(phone.calendar) ? phone.calendar : [];
    if (!items.length) {
      return '<div class="phone-empty">Calendar is clear — no upcoming events, bills, shifts, or meetups.</div>';
    }
    return items.map((it) => {
      const cat = String(it.category || 'event').toLowerCase();
      const catCls = ['event', 'bill', 'shift', 'meetup'].includes(cat) ? `cat-${cat}` : 'cat-event';
      const rowCls = [
        it.overdue ? 'is-overdue' : (it.is_today ? 'is-today' : ''),
        it.rel_path ? 'is-clickable' : '',
      ].filter(Boolean).join(' ');
      const dateBits = [it.date || 'Unscheduled', it.time || ''].filter(Boolean).join(' · ');
      const relAttr = it.rel_path ? `data-phone-rel="${esc(it.rel_path)}"` : '';
      return `
        <div class="phone-cal-row ${rowCls}" ${relAttr}>
          <div class="phone-cal-top">
            <div class="phone-cal-pills">
              <span class="phone-pill ${catCls}">${esc(it.category_label || cat)}</span>
              ${it.overdue ? '<span class="phone-pill flag-overdue">Overdue</span>' : ''}
              ${!it.overdue && it.is_today ? '<span class="phone-pill flag-today">Today</span>' : ''}
            </div>
            <span class="phone-cal-date">${esc(dateBits)}</span>
          </div>
          <div class="phone-cal-title">${esc(it.title || '')}</div>
          ${it.subtitle ? `<div class="phone-cal-sub">${esc(it.subtitle)}</div>` : ''}
        </div>`;
    }).join('');
  }

  /* --- Life-Sim Phone Feed (#10) --- */
  async function markPhoneFeedSeenIfNeeded() {
    const phone = state.data?.active?.sim?.phone;
    const unread = Number(phone?.badges?.unread_feed_count ?? phone?.feed?.unread_count ?? 0);
    if (!state.scenario || !phone?.enabled || unread <= 0 || state.phoneFeedMarkingSeen) return;
    state.phoneFeedMarkingSeen = true;
    try {
      const res = await callTool('ui_mark_feed_seen', {
        scenario: state.scenario,
        gm_reveal: Boolean(state.gmReveal),
      });
      if (res?.ok && res.phone && state.data?.active?.sim) {
        state.data.active.sim.phone = res.phone;
        state.lastSnapshotKey = computeSnapshotKey(state.data);
        renderHeader();
        renderPhoneDrawer();
      }
    } catch (_) {
      // Non-fatal: next open will retry
    } finally {
      state.phoneFeedMarkingSeen = false;
    }
  }

  function renderPhoneFeedHtml(phone) {
    const feed = phone.feed || {};
    const posts = Array.isArray(feed.posts) ? feed.posts : [];
    const active = state.data?.active;
    const castReg = buildCastRegistry(active?.overview?.cast || []);
    const contactSlugs = new Set((phone.contacts || []).map((c) => c.slug));
    const curLoc = String(active?.overview?.state?.location || '').trim();
    const mapOn = Boolean(active?.sim?.map?.enabled);
    const locHint = (mapOn && curLoc) ? `📍 Auto-tag: ${curLoc}` : 'Chirp · 0-token post';

    const composerHtml = `
      <div class="phone-feed-composer">
        <textarea id="phoneFeedInput" class="phone-feed-input" rows="2" placeholder="Post an update...">${esc(state.phoneFeedDraft || '')}</textarea>
        <div class="phone-feed-composer-bar">
          <span class="phone-feed-composer-meta" title="${esc(locHint)}">${esc(locHint)}</span>
          <button type="button" id="btnPhoneFeedPost" class="btn btn-xs btn-primary" ${state.phoneFeedPosting ? 'disabled' : ''}>${state.phoneFeedPosting ? 'Posting…' : 'Post'}</button>
        </div>
      </div>`;

    if (!posts.length) {
      return `${composerHtml}<div class="phone-empty">No social feed posts yet. Background updates from cast &amp; local accounts will appear here, or post your own update above.</div>`;
    }

    const cardsHtml = posts.map((p) => {
      const isPc = p.author_slug === 'pc';
      const isNpc = Boolean(p.author_slug && !isPc);
      const isKnownContact = Boolean(isNpc && contactSlugs.has(p.author_slug));
      const cColor = isNpc ? (castReg.bySlug[p.author_slug]?.color || '#7cc4fa') : '';
      const avCls = isPc ? 'is-pc' : (isNpc ? '' : 'is-local');
      const avStyle = isNpc ? `style="background:${cColor};"` : '';
      const cardCls = [
        !p.seen ? 'is-unread' : '',
        isPc ? 'is-pc' : '',
      ].filter(Boolean).join(' ');
      const relAttr = isKnownContact ? `data-phone-rel="cast/${esc(p.author_slug)}.md"` : '';
      const nameCls = isKnownContact ? 'phone-feed-name is-clickable' : 'phone-feed-name';
      const locLabel = p.location_name || p.location_id || '';
      const locHtml = locLabel ? `<span class="phone-feed-loc">📍 ${esc(locLabel)}</span>` : '';
      const replies = Array.isArray(p.replies) ? p.replies : [];
      const repliesHtml = replies.length
        ? `<div class="phone-feed-replies">${replies.map((r) => `
            <div class="phone-feed-reply">
              <div class="phone-feed-reply-head">
                <span><span class="phone-feed-reply-author">${esc(r.author_name || r.handle || 'Reply')}</span> <span class="phone-feed-handle">${esc(r.handle || '')}</span></span>
                <span class="phone-feed-ts">${esc(r.timestamp || '')}</span>
              </div>
              <div class="phone-feed-reply-body">${esc(r.body || '')}</div>
            </div>`).join('')}</div>`
        : '';

      return `
        <article class="phone-feed-card ${cardCls}" data-post-id="${esc(p.id || '')}">
          <div class="phone-feed-head">
            <span class="phone-feed-avatar ${avCls}" ${avStyle}>${esc(p.avatar_initial || '?')}</span>
            <div class="phone-feed-author-wrap">
              <div class="phone-feed-author-row">
                <span class="${nameCls}" ${relAttr}>${esc(p.author_name || 'Unknown')}</span>
                <span class="phone-feed-handle">${esc(p.handle || '')}</span>
              </div>
              <span class="phone-feed-ts">${esc(p.timestamp || '')}</span>
            </div>
          </div>
          ${locHtml}
          <div class="phone-feed-body">${esc(p.body || '')}</div>
          <div class="phone-feed-foot">
            <span>♥ ${Number(p.likes || 0)}</span>
            ${replies.length ? `<span>💬 ${replies.length}</span>` : ''}
          </div>
          ${repliesHtml}
        </article>`;
    }).join('');

    return `${composerHtml}<div class="phone-feed-list">${cardsHtml}</div>`;
  }

  function bindPhoneFeedHandlers(body, preserveFeedFocus, selStart, selEnd) {
    const input = $('phoneFeedInput');
    const postBtn = $('btnPhoneFeedPost');
    const submitFeedPost = async () => {
      if (!state.scenario || state.phoneFeedPosting) return;
      const text = String((input ? input.value : state.phoneFeedDraft) || '').trim();
      if (!text) {
        showToast('Write something before posting');
        if (input) input.focus();
        return;
      }
      state.phoneFeedPosting = true;
      if (postBtn) {
        postBtn.disabled = true;
        postBtn.textContent = 'Posting…';
      }
      try {
        const res = await callTool('ui_post_pc_update', {
          scenario: state.scenario,
          body: text,
          gm_reveal: Boolean(state.gmReveal),
        });
        if (res?.ok && state.data?.active?.sim) {
          state.phoneFeedDraft = '';
          if (res.phone) state.data.active.sim.phone = res.phone;
          state.lastSnapshotKey = computeSnapshotKey(state.data);
          renderHeader();
          renderPhoneDrawer();
          showToast('Posted to Social Feed');
        }
      } finally {
        state.phoneFeedPosting = false;
        const freshBtn = $('btnPhoneFeedPost');
        if (freshBtn) {
          freshBtn.disabled = false;
          freshBtn.textContent = 'Post';
        }
      }
    };
    if (input) {
      input.addEventListener('input', () => {
        state.phoneFeedDraft = input.value;
      });
      input.addEventListener('keydown', (e) => {
        if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
          e.preventDefault();
          submitFeedPost();
        }
      });
      if (preserveFeedFocus) {
        input.focus();
        if (selStart !== null && selEnd !== null) {
          try { input.setSelectionRange(selStart, selEnd); } catch (_) {}
        }
      }
    }
    if (postBtn) {
      postBtn.addEventListener('click', submitFeedPost);
    }
  }

  function renderPhoneDrawer() {
    const phone = state.data?.active?.sim?.phone;
    const body = $('phoneBody');
    if (!body) return;
    if (!phone || !phone.enabled) {
      body.innerHTML = '';
      return;
    }

    const clk = phone.clock || {};
    const clkStr = [clk.day_of_week, clk.time, clk.date].filter(Boolean).join(' · ');
    const phoneClockEl = $('phoneClock');
    if (phoneClockEl) phoneClockEl.textContent = clkStr || 'World Clock';
    const gmPill = $('phoneGmPill');
    if (gmPill) gmPill.style.display = phone.gm_reveal ? '' : 'none';

    const badges = phone.badges || {};
    const cCount = $('phoneTabContactsCount');
    if (cCount) cCount.textContent = String(badges.contacts_count ?? (phone.contacts || []).length);
    const tBadge = $('phoneTabTextsBadge');
    if (tBadge) {
      const unreadTexts = Number(badges.unread_texts_count ?? phone.texts?.unread_count ?? 0);
      tBadge.textContent = String(unreadTexts);
      tBadge.style.display = unreadTexts > 0 ? '' : 'none';
    }
    const bBadge = $('phoneTabBankBadge');
    if (bBadge) {
      const over = Number(badges.overdue_bills_count || 0);
      bBadge.textContent = String(over);
      bBadge.style.display = over > 0 ? '' : 'none';
    }
    const calCount = $('phoneTabCalCount');
    if (calCount) calCount.textContent = String(badges.upcoming_events_count ?? (phone.calendar || []).length);
    /* --- Life-Sim Phone Feed (#10) --- */
    const feedBadge = $('phoneTabFeedBadge');
    const feedCount = $('phoneTabFeedCount');
    if (feedBadge && feedCount) {
      const unreadFeed = Number(badges.unread_feed_count ?? phone.feed?.unread_count ?? 0);
      feedCount.textContent = String(unreadFeed);
      feedBadge.style.display = unreadFeed > 0 ? '' : 'none';
    }

    document.querySelectorAll('.phone-tab').forEach((btn) => {
      const active = btn.dataset.phoneTab === state.phoneTab;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });

    if (!state.phoneOpen) return;

    const activeEl = document.activeElement;
    const preserveSearchFocus = activeEl && activeEl.id === 'phoneContactSearch';
    const preserveFeedFocus = activeEl && activeEl.id === 'phoneFeedInput';
    const preserveMsgFocus = activeEl && activeEl.id === 'phoneMsgInput';
    const selStart = (preserveSearchFocus || preserveFeedFocus || preserveMsgFocus) ? activeEl.selectionStart : null;
    const selEnd = (preserveSearchFocus || preserveFeedFocus || preserveMsgFocus) ? activeEl.selectionEnd : null;

    const isConvoView = state.phoneTab === 'messages' && Boolean(state.phoneActiveThreadSlug);
    body.classList.toggle('is-convo', isConvoView);

    if (state.phoneTab === 'contacts') {
      body.innerHTML = renderPhoneContactsHtml(phone);
      const searchInput = $('phoneContactSearch');
      if (searchInput) {
        searchInput.addEventListener('input', () => {
          state.phoneContactQuery = searchInput.value;
          renderPhoneDrawer();
        });
        if (preserveSearchFocus) {
          searchInput.focus();
          if (selStart !== null && selEnd !== null) {
            try { searchInput.setSelectionRange(selStart, selEnd); } catch (_) {}
          }
        }
      }
      body.querySelectorAll('.phone-contact-text-btn').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          const slug = btn.dataset.phoneTextNpc;
          if (slug) openPhoneThread(slug);
        });
      });
      hydratePhoneAvatars(body);
    } else if (state.phoneTab === 'messages') {
      // Messages (#9)
      body.innerHTML = renderPhoneMessagesHtml(phone);
      wirePhoneMessagesEvents(body, phone, { preserveMsgFocus, selStart, selEnd });
      hydratePhoneAvatars(body);
    } else if (state.phoneTab === 'bank') {
      body.innerHTML = renderPhoneBankHtml(phone);
      body.querySelectorAll('.phone-pay-btn').forEach((btn) => {
        btn.addEventListener('click', async (e) => {
          e.stopPropagation();
          if (!state.scenario || btn.disabled) return;
          const bid = btn.dataset.phoneBill;
          btn.disabled = true;
          try {
            const res = await callTool('ui_pay_bill', {
              scenario: state.scenario,
              bill_id: bid,
              gm_reveal: Boolean(state.gmReveal),
            });
            if (res?.ok && state.data?.active) {
              if (res.economy) state.data.active.economy = res.economy;
              if (res.state && state.data.active.overview) state.data.active.overview.state = res.state;
              if (res.phone && state.data.active.sim) state.data.active.sim.phone = res.phone;
              state.lastSnapshotKey = computeSnapshotKey(state.data);
              renderHeader();
              renderSceneBanner();
              renderSheets();
              renderPhoneDrawer();
              showToast(`Paid ${res.bill?.name || bid} (${res.cash_formatted || ''} left)`);
            }
          } finally {
            btn.disabled = false;
          }
        });
      });
    } else if (state.phoneTab === 'calendar') {
      body.innerHTML = renderPhoneCalendarHtml(phone);
    /* --- Life-Sim Phone Feed (#10) --- */
    } else if (state.phoneTab === 'feed') {
      body.innerHTML = renderPhoneFeedHtml(phone);
      bindPhoneFeedHandlers(body, preserveFeedFocus, selStart, selEnd);
    }
    // Future Phone tab render hook: Social Feed (#10)

    body.querySelectorAll('[data-phone-rel]').forEach((card) => {
      card.addEventListener('click', () => {
        const rel = card.dataset.phoneRel;
        if (!rel) return;
        setPhoneOpen(false);
        setDrawer('lore');
        openEntryOverlay(rel);
      });
    });
  }

  /* --- Life-Sim Phone Texts (#9) --- */
  function hydratePhoneAvatars(container) {
    if (!container) return;
    const active = state.data?.active;
    const portraits = active?.portraits_info || {};
    const castReg = buildCastRegistry(active?.overview?.cast || []);
    container.querySelectorAll('.phone-avatar[data-has-portrait="1"]').forEach((av) => {
      const cSlug = av.dataset.phoneSlug;
      const pInfo = portraits[String(cSlug || '').toLowerCase()];
      const cColor = castReg.bySlug[cSlug]?.color || '#7cc4fa';
      hydratePortraitEl(av, state.scenario, cSlug, pInfo?.mtime || 0, av.textContent, cColor);
    });
  }

  function formatMeetupPillLabel(meetup) {
    if (!meetup || typeof meetup !== 'object') return '';
    const loc = meetup.location || '';
    const room = meetup.room ? ` — ${meetup.room}` : '';
    const until = meetup.until ? ` · until ${meetup.until}` : (meetup.start_time ? ` · ${meetup.start_time}` : '');
    const base = `${loc}${room}`.trim() || (meetup.reason || 'Meetup');
    return `Meetup: ${base}${until}`;
  }

  async function markPhoneThreadRead(npcSlug) {
    if (!state.scenario || !npcSlug) return;
    const res = await callTool('ui_mark_text_read', {
      scenario: state.scenario,
      npc_slug: npcSlug,
      gm_reveal: Boolean(state.gmReveal),
    });
    if (res?.ok && res.phone && state.data?.active?.sim) {
      state.data.active.sim.phone = res.phone;
      state.lastSnapshotKey = computeSnapshotKey(state.data);
      renderHeader();
      renderPhoneDrawer();
    }
  }

  function openPhoneThread(npcSlug) {
    if (!npcSlug) return;
    state.phoneTab = 'messages';
    state.phoneActiveThreadSlug = npcSlug;
    state.phoneNewTextPickerOpen = false;
    if (!state.phoneOpen) {
      setPhoneOpen(true);
    } else {
      renderPhoneDrawer();
    }
    const threads = state.data?.active?.sim?.phone?.texts?.threads || [];
    const target = threads.find((t) => t.npc_slug === npcSlug);
    if (target && Number(target.unread_count || 0) > 0) {
      markPhoneThreadRead(npcSlug);
    }
  }

  async function submitPhoneText(npcSlug) {
    if (!state.scenario || !npcSlug || state.phoneSendingText) return;
    const inputEl = $('phoneMsgInput');
    const raw = inputEl ? inputEl.value : (state.phoneTextDrafts[npcSlug] || '');
    const bodyText = String(raw || '').trim();
    if (!bodyText) return;

    state.phoneSendingText = true;
    const sendBtn = $('btnPhoneMsgSend');
    if (sendBtn) sendBtn.disabled = true;
    try {
      const res = await callTool('ui_send_text', {
        scenario: state.scenario,
        npc_slug: npcSlug,
        body: bodyText,
        gm_reveal: Boolean(state.gmReveal),
      });
      if (res?.ok) {
        state.phoneTextDrafts[npcSlug] = '';
        if (res.phone && state.data?.active?.sim) {
          state.data.active.sim.phone = res.phone;
          state.lastSnapshotKey = computeSnapshotKey(state.data);
        }
        renderHeader();
        renderPhoneDrawer();
        const msgList = $('phoneMsgList');
        if (msgList) msgList.scrollTop = msgList.scrollHeight;
        if (state.canSendMessage && res.dispatch_prompt) {
          showToast(`Sent text to ${res.npc_name || npcSlug} — awaiting quick reply...`);
          await sendChat(res.dispatch_prompt);
        } else {
          showToast(`Saved text to ${res.npc_name || npcSlug}`);
        }
      }
    } finally {
      state.phoneSendingText = false;
      const btnNow = $('btnPhoneMsgSend');
      if (btnNow) btnNow.disabled = false;
    }
  }

  function renderPhoneMessagesHtml(phone) {
    const active = state.data?.active;
    const castReg = buildCastRegistry(active?.overview?.cast || []);
    const contacts = Array.isArray(phone.contacts) ? phone.contacts : [];
    const contactsBySlug = {};
    contacts.forEach((c) => { contactsBySlug[c.slug] = c; });
    const threads = Array.isArray(phone.texts?.threads) ? phone.texts.threads : [];

    // Conversation view
    if (state.phoneActiveThreadSlug) {
      const slug = state.phoneActiveThreadSlug;
      const thread = threads.find((t) => t.npc_slug === slug);
      const contact = contactsBySlug[slug];
      const npcName = contact?.name || thread?.npc_name || slug;
      const npcRel = contact?.rel_path || thread?.rel_path || `cast/${slug}.md`;
      const avatarInitial = contact?.avatar_initial || thread?.avatar_initial || (npcName[0] ? npcName[0].toUpperCase() : '?');
      const hasPortrait = Boolean(contact?.portrait_available || thread?.portrait_available);
      const cColor = castReg.bySlug[slug]?.color || '#7cc4fa';
      const subBits = [
        contact?.role || thread?.role || '',
        contact?.whereabouts_known ? contact.whereabouts : '',
      ].filter(Boolean);
      const subLine = subBits.join(' · ') || 'Off-screen text thread';
      const messages = Array.isArray(thread?.messages) ? thread.messages : [];
      const draft = state.phoneTextDrafts[slug] || '';

      const bubblesHtml = messages.length
        ? messages.map((m) => {
            const isPc = m.sender === 'pc';
            const rowCls = isPc ? 'is-pc' : 'is-npc';
            const meetupHtml = m.meetup_override
              ? `<div class="phone-meetup-pill">📍 ${esc(formatMeetupPillLabel(m.meetup_override))}</div>`
              : '';
            return `
              <div class="phone-msg-row ${rowCls}">
                <div class="phone-msg-bubble">${esc(m.body || '')}</div>
                ${meetupHtml}
                <div class="phone-msg-time">${esc(m.timestamp || '')}</div>
              </div>`;
          }).join('')
        : `<div class="phone-empty">No messages with <strong>${esc(npcName)}</strong> yet. Send a quick text below!</div>`;

      return `
        <div class="phone-convo-wrap">
          <div class="phone-convo-head">
            <button type="button" id="btnPhoneBackThreads" class="btn btn-xs btn-ghost" title="Back to threads">← Back</button>
            <span class="phone-avatar" data-phone-slug="${esc(slug)}" data-has-portrait="${hasPortrait ? '1' : '0'}" style="background:${cColor};">${esc(avatarInitial)}</span>
            <div class="phone-convo-title" data-phone-rel="${esc(npcRel)}" title="Open ${esc(npcName)}'s cast card">
              <div class="phone-convo-name">${esc(npcName)}</div>
              <div class="phone-convo-sub">${esc(subLine)}</div>
            </div>
          </div>
          <div id="phoneMsgList" class="phone-msg-list">${bubblesHtml}</div>
          <div id="phoneMsgComposer" class="phone-msg-composer">
            <textarea id="phoneMsgInput" class="phone-msg-input" rows="1" placeholder="Text ${esc(npcName)}...">${esc(draft)}</textarea>
            <button type="button" id="btnPhoneMsgSend" class="btn btn-xs btn-primary" ${state.phoneSendingText ? 'disabled' : ''}>Send</button>
          </div>
        </div>`;
    }

    // Thread list view
    const headerBar = `
      <div class="phone-texts-bar">
        <div class="phone-section-hd" style="margin:0;"><span>Conversations</span><span>${threads.length}</span></div>
        <button type="button" id="btnPhoneNewText" class="btn btn-xs btn-primary">+ New Text</button>
      </div>`;

    let pickerHtml = '';
    if (state.phoneNewTextPickerOpen) {
      const pickerItems = contacts.length
        ? contacts.map((c) => {
            const cColor = castReg.bySlug[c.slug]?.color || '#7cc4fa';
            return `
              <button type="button" class="phone-picker-item" data-phone-pick-npc="${esc(c.slug)}">
                <span class="phone-avatar" style="width:24px;height:24px;font-size:11px;background:${cColor};" data-phone-slug="${esc(c.slug)}" data-has-portrait="${c.portrait_available ? '1' : '0'}">${esc(c.avatar_initial || '?')}</span>
                <span>${esc(c.name)}</span>
                ${c.role ? `<span class="phone-picker-sub">${esc(c.role)}</span>` : ''}
              </button>`;
          }).join('')
        : '<div class="phone-empty">No active NPC contacts in cast/ yet.</div>';
      pickerHtml = `
        <div class="phone-new-text-picker">
          <div class="phone-picker-hd">
            <span>Start text with…</span>
            <button type="button" id="btnPhoneClosePicker" class="btn btn-xs btn-ghost">✕</button>
          </div>
          <div class="phone-picker-list">${pickerItems}</div>
        </div>`;
    }

    if (!threads.length) {
      return `${headerBar}${pickerHtml}<div class="phone-empty">No text threads yet. Tap <strong>+ New Text</strong> or click <strong>💬 Text</strong> on any Contact to message them off-screen.</div>`;
    }

    const listHtml = threads.map((t) => {
      const slug = t.npc_slug;
      const contact = contactsBySlug[slug];
      const npcName = contact?.name || t.npc_name || slug;
      const avatarInitial = contact?.avatar_initial || t.avatar_initial || (npcName[0] ? npcName[0].toUpperCase() : '?');
      const hasPortrait = Boolean(contact?.portrait_available || t.portrait_available);
      const cColor = castReg.bySlug[slug]?.color || '#7cc4fa';
      const unread = Number(t.unread_count || 0);
      const prefix = t.last_sender === 'pc' ? 'You: ' : '';
      const meetupTag = t.last_has_meetup ? '📍 ' : '';
      const preview = `${meetupTag}${prefix}${t.last_body || 'No messages yet'}`;
      return `
        <div class="phone-thread-card ${unread > 0 ? 'is-unread' : ''}" data-phone-thread="${esc(slug)}">
          <span class="phone-avatar" data-phone-slug="${esc(slug)}" data-has-portrait="${hasPortrait ? '1' : '0'}" style="background:${cColor};">${esc(avatarInitial)}</span>
          <div class="phone-thread-main">
            <div class="phone-thread-top">
              <span class="phone-thread-name">${unread > 0 ? '<span class="phone-unread-dot" aria-label="Unread"></span>' : ''}${esc(npcName)}</span>
              <span class="phone-thread-time">${esc(t.last_timestamp || '')}</span>
            </div>
            <div class="phone-thread-preview-row">
              <span class="phone-thread-preview">${esc(preview)}</span>
              ${unread > 0 ? `<span class="phone-thread-unread-pill">${unread}</span>` : ''}
            </div>
          </div>
        </div>`;
    }).join('');

    return `${headerBar}${pickerHtml}${listHtml}`;
  }

  function wirePhoneMessagesEvents(body, phone, focusState) {
    if (state.phoneActiveThreadSlug) {
      const slug = state.phoneActiveThreadSlug;
      const backBtn = $('btnPhoneBackThreads');
      if (backBtn) {
        backBtn.addEventListener('click', () => {
          state.phoneActiveThreadSlug = null;
          renderPhoneDrawer();
        });
      }
      const msgList = $('phoneMsgList');
      if (msgList) {
        msgList.scrollTop = msgList.scrollHeight;
      }
      const inputEl = $('phoneMsgInput');
      if (inputEl) {
        inputEl.addEventListener('input', () => {
          state.phoneTextDrafts[slug] = inputEl.value;
        });
        inputEl.addEventListener('keydown', (e) => {
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            submitPhoneText(slug);
          }
        });
        if (focusState?.preserveMsgFocus) {
          inputEl.focus();
          if (focusState.selStart !== null && focusState.selEnd !== null) {
            try { inputEl.setSelectionRange(focusState.selStart, focusState.selEnd); } catch (_) {}
          }
        }
      }
      const sendBtn = $('btnPhoneMsgSend');
      if (sendBtn) {
        sendBtn.addEventListener('click', () => submitPhoneText(slug));
      }
      return;
    }

    const newBtn = $('btnPhoneNewText');
    if (newBtn) {
      newBtn.addEventListener('click', () => {
        state.phoneNewTextPickerOpen = !state.phoneNewTextPickerOpen;
        renderPhoneDrawer();
      });
    }
    const closePickerBtn = $('btnPhoneClosePicker');
    if (closePickerBtn) {
      closePickerBtn.addEventListener('click', () => {
        state.phoneNewTextPickerOpen = false;
        renderPhoneDrawer();
      });
    }
    body.querySelectorAll('[data-phone-pick-npc]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const slug = btn.dataset.phonePickNpc;
        if (slug) openPhoneThread(slug);
      });
    });
    body.querySelectorAll('[data-phone-thread]').forEach((card) => {
      card.addEventListener('click', () => {
        const slug = card.dataset.phoneThread;
        if (slug) openPhoneThread(slug);
      });
    });
  }

  if ($('btnPhone')) {
    $('btnPhone').addEventListener('click', () => setPhoneOpen(!state.phoneOpen));
  }
  if ($('btnClosePhone')) {
    $('btnClosePhone').addEventListener('click', () => setPhoneOpen(false));
  }
  if ($('phoneDrawerOverlay')) {
    $('phoneDrawerOverlay').addEventListener('click', (e) => {
      if (e.target === $('phoneDrawerOverlay')) setPhoneOpen(false);
    });
  }
  document.querySelectorAll('.phone-tab').forEach((btn) => {
    btn.addEventListener('click', () => setPhoneTab(btn.dataset.phoneTab));
  });

  // MCP Apps lifecycle
  app.ontoolinput = ({ arguments: args } = {}) => {
    state.pinnedToolScenario = args?.scenario || null;
  };
  app.ontoolresult = (result) => {
    if (result?.structuredContent) {
      applyDashboard(result.structuredContent);
      const t = result.structuredContent.tab;
      if (t === 'map' && $('tabMap') && $('tabMap').style.display !== 'none') setTab('map');
      else if (t && t !== 'story' && ['lore', 'sheets', 'director', 'oracles', 'settings'].includes(t)) setDrawer(t);
      if (state.hostReady) {
        refreshDashboard({ scenario: state.pinnedToolScenario || null, silent: true });
      }
    }
  };
  app.onhostcontextchanged = (ctx) => {
    if (ctx?.theme) {
      state.theme = ctx.theme;
      if (applyDocumentTheme) applyDocumentTheme(ctx.theme);
      if (state.data) { renderStory(false); renderMap(); renderLore(); renderDirector(); renderSettings(); }
    }
    if (ctx?.styles?.variables && applyHostStyleVariables) applyHostStyleVariables(ctx.styles.variables);
  };

  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) { state.theme = ctx.theme; if (applyDocumentTheme) applyDocumentTheme(ctx.theme); }
  if (ctx?.styles?.variables && applyHostStyleVariables) applyHostStyleVariables(ctx.styles.variables);
  const caps = app.getHostCapabilities() || {};
  state.canSendMessage = Boolean(caps.message);
  state.canUpdateContext = Boolean(caps.updateModelContext);
  state.hostReady = true;

  if (state.data) {
    renderAll();
    refreshDashboard({ scenario: state.pinnedToolScenario || null, silent: true });
  } else {
    await refreshDashboard({ scenario: state.pinnedToolScenario || null });
  }

  // Live elapsed counter + auto-sync (1.5s while awaiting Narrator, 6s idle)
  let pollTick = 0;
  setInterval(() => {
    if (state.awaitingNarrator) {
      const el = $('pendingElapsed');
      if (el) el.textContent = `${Math.max(0, Math.floor((Date.now() - state.awaitingStartedAt) / 1000))}s`;
    }
    if (document.hidden || state.pollInFlight || !state.scenario || state.drawerEditing || state.editingTurnIndex !== null || state.isDraggingPin || state.mapQuickAdd) return;
    pollTick += 1;
    if (state.awaitingNarrator || pollTick % 4 === 0) {
      refreshDashboard({ silent: true, onlyIfChanged: true });
    }
  }, 1500);
})();
