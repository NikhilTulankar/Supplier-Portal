/* Supplier portal. Plain JavaScript, no build step.
 *
 * Every page is a function that returns markup made with html`...`, which escapes
 * all values. Never put data into the page any other way.
 */
(() => {
	"use strict";

	const boot = JSON.parse(document.getElementById("boot").textContent);
	const can = boot.features;
	const express = !["modern", "classic"].includes(boot.design);
	const fusion = boot.design === "fusion"; // builds on Express
	const modern = express || boot.design === "modern"; // both share the frame and icons
	const app = document.getElementById("app");
	let supplier = pickSupplier();
	let counts = {};
	let dirty = false;
	let renderId = 0;

	// ---------- helpers ----------

	class Markup {
		constructor(text) { this.text = text; }
		toString() { return this.text; }
	}
	const escapeHtml = (value) =>
		String(value).replace(/[&<>"'`]/g, (c) => `&#${c.charCodeAt(0)};`);
	const toMarkup = (value) => {
		if (value instanceof Markup) return value.text;
		if (Array.isArray(value)) return value.map(toMarkup).join("");
		if (value === null || value === undefined || value === false || value === true) return "";
		return escapeHtml(value);
	};
	const html = (parts, ...values) =>
		new Markup(parts.reduce((out, part, i) => out + toMarkup(values[i - 1]) + part));

	/** Line icon, drawn only in the Modern design. */
	const icon = (name) => modern && window.PORTAL_ICONS[name]
		? new Markup(`<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${window.PORTAL_ICONS[name]}</svg>`) : "";

	const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
	const date = (value) => {
		if (!value) return "";
		const [y, m, d] = String(value).slice(0, 10).split("-");
		return `${Number(d)} ${MONTHS[m - 1]} ${y}`;
	};
	const daysFromToday = (value) =>
		Math.round((Date.parse(String(value).slice(0, 10)) - Date.parse(boot.today)) / 864e5);
	const due = (value) => {
		if (!value) return "";
		const days = daysFromToday(value);
		if (days < 0) return html`<span class="late">${-days} ${days === -1 ? "day" : "days"} late</span>`;
		if (days === 0) return html`<span class="late">Today</span>`;
		if (days === 1) return "Tomorrow";
		return days <= 14 ? `In ${days} days` : date(value);
	};
	const locale = (currency) => (currency === "INR" ? "en-IN" : "en-US");
	const money = (value, currency) => {
		try {
			return new Intl.NumberFormat(locale(currency), { style: "currency", currency }).format(value || 0);
		} catch {
			return `${currency || ""} ${number(value)}`;
		}
	};
	const number = (value) =>
		new Intl.NumberFormat("en-IN", { maximumFractionDigits: 3 }).format(value || 0);
	const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
	const path = (...parts) => "#/" + parts.map(encodeURIComponent).join("/");
	const $ = (selector, root = app) => root.querySelector(selector);
	const $$ = (selector, root = app) => [...root.querySelectorAll(selector)];

	function pickSupplier() {
		let saved = null;
		try { saved = localStorage.getItem("supplier-portal"); } catch { /* storage blocked */ }
		const known = boot.suppliers.map((row) => row.name);
		return known.includes(saved) ? saved : known[0];
	}

	// ---------- server ----------

	const url = (method, args) => {
		const query = new URLSearchParams({ supplier });
		for (const [key, value] of Object.entries(args || {})) if (value) query.set(key, value);
		return `/api/method/supplier_portal.api.${method}?${query}`;
	};

	async function read(response) {
		const body = await response.json().catch(() => ({}));
		if (response.ok) return body.message;
		if (body.session_expired || response.status === 401) {
			location.href = "/login?redirect-to=/supplier-portal";
			return new Promise(() => {});
		}
		let message = "";
		try {
			message = JSON.parse(body._server_messages || "[]")
				.map((row) => JSON.parse(row).message)
				.pop();
		} catch { /* fall through to the general message */ }
		const plain = new DOMParser().parseFromString(message || "", "text/html").body.textContent;
		throw new Error(
			plain || (response.status === 413
				? "The file is too large for the server."
				: "The server could not complete this. Try again, and contact your buyer if it keeps happening.")
		);
	}

	const fetchNow = async (method, args) => {
		let response;
		try {
			response = await fetch(url(method, args), { headers: { Accept: "application/json" } });
		} catch {
			throw new Error("No connection to the server. Check your internet and try again.");
		}
		return read(response);
	};

	/** For pages: once the user has opened another page, the old one simply stops here. */
	const get = async (method, args) => {
		const id = renderId;
		const result = await fetchNow(method, args).catch((problem) => {
			if (id === renderId) throw problem;
		});
		return id === renderId ? result : new Promise(() => {});
	};

	const post = async (method, args, file) => {
		const form = new FormData();
		form.set("supplier", supplier);
		for (const [key, value] of Object.entries(args)) {
			if (value === null || value === undefined) continue;
			form.set(key, typeof value === "object" ? JSON.stringify(value) : value);
		}
		for (const one of [file].flat()) if (one) form.append("file", one);
		let response;
		try {
			response = await fetch(`/api/method/supplier_portal.api.${method}`, {
				method: "POST",
				headers: { Accept: "application/json", "X-Frappe-CSRF-Token": boot.csrf_token },
				body: form,
			});
		} catch {
			throw new Error("No connection to the server. Check your internet and try again.");
		}
		return read(response);
	};

	// ---------- shared pieces ----------

	const TAGS = {
		Open: "wait", "Under review": "wait", "Pending Review": "wait", "In Transit": "wait", Unpaid: "wait", "Partly paid": "wait",
		Quoted: "good", Paid: "good", Received: "good", Approved: "good", Accepted: "good",
		Overdue: "bad", Rejected: "bad", Declined: "bad", Returned: "bad", "Partly rejected": "bad", "Accepted in full": "good", "Change Declined": "bad",
	};
	const LABELS = { "In Transit": "In transit", "Pending Review": "Waiting for review" };
	const tag = (status) => html`<span class="tag ${TAGS[status] || ""}">${LABELS[status] || status}</span>`;

	const STAGES = [["confirmed", "Confirmed"], ["shipped", "Shipped"], ["received", "Received"], ["invoiced", "Invoiced"], ["paid", "Paid"]];
	const TRUCK = new Markup(`<svg class="truck" viewBox="0 0 92 46" aria-hidden="true">
		<rect class="cargo" x="2" y="4" width="54" height="30" rx="4"/><path class="rib" d="M15 10v18M28 10v18M41 10v18"/>
		<path class="cab" d="M59 12h14.5c1.6 0 3 .8 3.9 2.100l8.200 11.600c.600.800.900 1.700.900 2.700V34H59z"/><path class="glass" d="M64 16.500h8.600l5.900 8.500H64z"/>
		<circle class="tyre" cx="17" cy="37" r="7"/><circle class="tyre" cx="42" cy="37" r="7"/><circle class="tyre" cx="73" cy="37" r="7"/>
		<circle class="hub" cx="17" cy="37" r="2.600"/><circle class="hub" cx="42" cy="37" r="2.600"/><circle class="hub" cx="73" cy="37" r="2.600"/></svg>`);

	/** The stages of one order. Service orders are finished and approved instead of shipped and received. */
	const SERVICE = { shipped: "Work done", received: "Approved" };
	const stagesOf = (progress) => STAGES.filter(([key]) => progress[key] !== null)
		.map(([key, label]) => [key, (progress.service && SERVICE[key]) || label]);

	/** How far along an order is, in words for screen readers. */
	const inWords = (progress) => stagesOf(progress).map(([key, label]) => `${label} ${progress[key]}%`).join(", ");

	/** Express and Fusion: the order as a road, with the truck at the furthest point reached. */
	const road = (progress) => {
		const shown = stagesOf(progress);
		let at = 0;
		shown.forEach(([key], i) => { if (progress[key] > 0) at = i ? i - 1 + progress[key] / 100 : 0; });
		const summary = shown.map(([key, label]) => `${label} ${progress[key]}%`).join(", ");
		return html`<div class="road" role="img" aria-label="${summary}" style="--at:${at / (shown.length - 1)};--stops:${shown.length}">
			<div class="lane"><i></i>${TRUCK}</div><div class="stops">${shown.map(([key, label]) => html`<span class="${progress[key] >= 100 ? "full" : progress[key] ? "part" : ""}"><b></b><em>${label}</em><small>${
				key === "confirmed" ? (progress[key] ? "Yes" : "Not yet") : `${progress[key]}%`}</small></span>`)}</div></div>`;
	};
	const step = (n, text) => (express ? html`<h2 class="step"><span>${n}</span>${text}</h2>` : "");

	/** Express design: a form next to a live picture of the paper it produces. */
	const withPaper = (form) => (express ? html`<div class="desk">${form}<aside class="paper" id="paper" aria-label="Preview"></aside></div>` : form);
	function bindPaper(form, draw) {
		if (!express) return;
		const show = () => { $("#paper").innerHTML = String(draw(Object.fromEntries(new FormData(form)), itemRows())); };
		form.addEventListener("input", show);
		show();
	}
	const line = (label, value) => html`<div class="pair"><span>${label}</span><strong class="${value ? "" : "blank"}">${value || "Not filled in"}</strong></div>`;

	const track = (progress, big) => {
		if (express && big) return html`<section class="roadbox">${road(progress)}</section>`;
		const shown = stagesOf(progress);
		const summary = shown.map(([key, label]) => `${label} ${progress[key]}%`).join(", ");
		return html`<div class="track ${big ? "big" : ""}" role="img" aria-label="${summary}" title="${summary}">${shown.map(
			([key, label]) => html`<span class="${progress[key] >= 100 ? "full" : progress[key] ? "part" : ""}">${big ? icon(key) : ""}<b><i style="width:${progress[key]}%"></i></b><em>${label}<small>${
				key === "confirmed" ? (progress[key] ? "Yes" : "Not yet") : `${progress[key]}%`
			}</small></em></span>`
		)}</div>`;
	};
	const orderStatus = (row) => {
		if (row.status === "On Hold") return tag("On hold");
		if (["Completed", "Closed", "Delivered"].includes(row.status)) return tag(row.status);
		if (row.supplier_response === "Change Requested") return html`<span class="tag">Change requested</span>`;
		if (row.needs_confirmation) return html`<span class="tag wait">Needs confirmation</span>`;
		if (row.can_ship) return html`<span class="tag wait">To ship</span>`;
		if (row.can_report) return html`<span class="tag wait">Work to report</span>`;
		if (row.can_invoice) return html`<span class="tag wait">Ready to invoice</span>`;
		return tag("In progress");
	};
	const items = (row) =>
		row.item_count > 1 ? `${row.first_item} and ${row.item_count - 1} more` : row.first_item;
	const codes = (row) => {
		const text = [
			row.item_code !== row.item_name && row.item_code,
			row.supplier_part_no && `Your part ${row.supplier_part_no}`,
		].filter(Boolean).join(", ");
		return text ? html`<div class="soft">${text}</div>` : "";
	};
	const empty = (title, text) => html`<div class="empty"><strong>${title}</strong>${text}</div>`;
	const files = (rows) =>
		rows.map((row) => html`<div><a href="${url("account.download_file", { file: row.name })}">${row.file_name}</a></div>`);
	const pdf = (doctype, name) => url("account.download_pdf", { doctype, name });
	const fact = (label, value) => (value ? html`<div><dt>${label}</dt><dd class="pre">${value}</dd></div>` : "");
	const tabs = (current, options, base) => html`<div class="tabs">${options.map(
		([key, label]) => html`<a href="${path(base)}?view=${key}" ${key === current ? html`aria-current="true"` : ""}>${label}</a>`
	)}</div>`;
	const field = (name, label, control, hint, wide) => html`<div class="field ${wide ? "wide" : ""}">
		<label for="f-${name}">${label}</label>${control}${hint ? html`<div class="hint">${hint}</div>` : ""}</div>`;
	const input = (name, label, { type = "text", value = "", hint = "", required = false, wide = false, min = "", max = "" } = {}) =>
		field(name, label, html`<input id="f-${name}" name="${name}" type="${type}" value="${value ?? ""}" ${required ? html`required` : ""}
			${min ? html`min="${min}"` : ""} ${max ? html`max="${max}"` : ""} ${type === "text" ? html`maxlength="140"` : ""}
			${type === "number" ? html`step="any"` : ""}>`, hint, wide);
	const textarea = (name, label, { value = "", hint = "", required = false } = {}) =>
		field(name, label, html`<textarea id="f-${name}" name="${name}" ${required ? html`required` : ""} maxlength="2000">${value}</textarea>`, hint, true);
	const upload = (label, required, hint, many) => express
		? html`<div class="field wide"><span class="label">${label}</span><label class="drop"><input id="f-file" name="file" type="file" aria-label="${label}" accept=".pdf,.png,.jpg,.jpeg,.xlsx,.docx" ${many ? html`multiple` : ""} ${required ? html`required` : ""}>
			${icon("document")}<span><strong>${many ? "Drop files here or choose them" : "Drop a file here or choose one"}</strong><small>${hint || `PDF, image, Word or Excel, up to ${boot.max_mb} MB`}</small></span></label></div>`
		: field("file", label, html`<input id="f-file" name="file" type="file" accept=".pdf,.png,.jpg,.jpeg,.xlsx,.docx" ${many ? html`multiple` : ""} ${required ? html`required` : ""}>`,
			hint || `PDF, image, Word or Excel, up to ${boot.max_mb} MB`, true);

	const SECTIONS = { "Request for Quotation": "rfqs", "Purchase Order": "orders", "Purchase Receipt": "receipts", "Purchase Invoice": "invoices" };
	const threadLink = (row) => SECTIONS[row.reference_doctype] ? path(SECTIONS[row.reference_doctype], row.reference_name) : path("messages", "general");
	const threadName = (row) => (row.reference_doctype === "Supplier" ? "General questions" : row.reference_name);

	const messages = (doctype, name, rows) => html`<section class="chat" data-doctype="${doctype}" data-name="${name}">
		<h2>Messages with the buyer</h2>
		<ul>${chatRows(rows)}</ul>
		<form><label class="soft small" for="chat-text">Write to the buyer${doctype === "Supplier" ? "" : ` about ${name}`}</label>
			<textarea id="chat-text" name="message" required maxlength="2000"></textarea>
			<p class="error" role="alert"></p>
			<button class="btn">Send message</button></form></section>`;
	const chatRows = (rows) => rows.map((row) => html`<li class="${row.sent_by === "Supplier" ? "mine" : ""}">
		<span class="small">${row.sender_name}, ${date(row.creation)}</span><span class="pre">${row.message}</span></li>`);

	function bindMessages(rows) {
		const box = $(".chat");
		if (!box) return;
		if ((rows || []).some((row) => row.sent_by === "Buyer" && !row.seen_by_supplier)) {
			post("account.mark_seen", { doctype: box.dataset.doctype, name: box.dataset.name })
				.then(refreshCounts).catch(() => {});
		}
		onSubmit($("form", box), async (values, form) => {
			const rows = await post("account.send_message", {
				doctype: box.dataset.doctype, name: box.dataset.name, message: values.message,
			});
			$("ul", box).innerHTML = chatRows(rows).join("");
			form.reset();
			toast("Message sent");
		});
	}

	function toast(text) {
		const box = document.getElementById("toast");
		box.textContent = text;
		clearTimeout(toast.timer);
		toast.timer = setTimeout(() => (box.textContent = ""), 5000);
	}

	/** Run `action` on submit: one request at a time, errors shown inside the form. */
	function onSubmit(form, action) {
		form.addEventListener("submit", async (event) => {
			event.preventDefault();
			const button = event.submitter || $("button", form);
			if (button.disabled) return;
			const error = $(".error", form);
			error.textContent = "";
			button.disabled = true;
			try {
				const data = new FormData(form);
				const file = data.get("file");
				data.delete("file");
				if (file && file.size > boot.max_mb * 1024 * 1024) {
					throw new Error(`The file is larger than ${boot.max_mb} MB.`);
				}
				dirty = false;
				await action(Object.fromEntries(data), form, file && file.size ? file : null);
			} catch (problem) {
				dirty = true;
				error.textContent = problem.message;
				error.scrollIntoView({ block: "nearest" });
			} finally {
				button.disabled = false;
			}
		});
	}

	/** Small form in a dialog. */
	function ask({ title, text, body, button, action }) {
		const dialog = document.createElement("dialog");
		dialog.innerHTML = html`<form><h2>${title}</h2>${text ? html`<p class="soft">${text}</p>` : ""}
			<div class="fields">${body || ""}</div><p class="error" role="alert"></p>
			<div class="actions"><button class="btn main">${button}</button>
			<button class="btn" type="button" data-close>Go back</button></div></form>`;
		app.append(dialog);
		dialog.addEventListener("close", () => { dialog.remove(); dirty = false; });
		$("[data-close]", dialog).addEventListener("click", () => dialog.close());
		onSubmit($("form", dialog), async (...args) => {
			await action(...args);
			dialog.close();
		});
		dialog.showModal();
	}

	/** Item rows of a form as [{name, ...fields}]. */
	const itemRows = () =>
		$$("tr[data-item]").map((row) => {
			const out = { name: row.dataset.item };
			for (const box of $$("input", row)) out[box.dataset.field] = box.value;
			return out;
		});

	const done = async (message, target) => {
		dirty = false;
		toast(message);
		refreshCounts();
		if (target && location.hash !== target) location.hash = target;
		else await render();
	};

	// ---------- pages ----------

	const VERBS = { quote: "Quote", confirm: "Confirm", ship: "Ship", service: "Report", invoice: "Invoice", document: "Renew" };
	const jobLink = (task) => ({
		quote: path("rfqs", task.name), confirm: path("orders", task.name), ship: path("orders", task.name, "ship"), service: path("orders", task.name, "work"),
		invoice: path("orders", task.name, "invoice"), document: path("documents"),
	}[task.kind]);

	const pages = {
		async home() {
			const data = await get("home.get_home");
			setCounts(data);
			if (fusion) return fusionHome(data);
			const shown = modern ? data.tasks.slice(0, 60) : data.tasks.slice(0, 12);
			if (modern) after(bindTaskFilters);

			const next = data.deliveries[0];
			const headline = data.tasks.length ? `${plural(data.tasks.length, "thing")} waiting on you` : "Nothing is waiting on you";
			const hero = express ? html`<div class="hero"><div class="say"><h1>${headline}</h1>${boot.welcome ? html`<p class="pre">${boot.welcome}</p>` : ""}</div>
				${next ? html`<div class="next"><div><span>Next delivery</span><a href="${path("orders", next.name)}">${next.name}</a><p>${next.items}</p></div><div class="when">${due(next.date)}</div></div>${road(next.progress)}` : ""}</div>` : "";
			return html`${hero}
				${boot.welcome && !express ? html`<div class="note pre">${boot.welcome}</div>` : ""}
				<div class="home"><div>
					<section>${express ? "" : html`<h1>${data.tasks.length ? `${plural(data.tasks.length, "thing")} waiting on you` : "Nothing is waiting on you"}</h1>`}
						${modern && data.tasks.length ? taskFilters(data.tasks) : ""}
						${shown.length ? html`<ul class="tasks">${shown.map((task) => html`<li data-kind="${task.kind}">${icon(task.kind)}
							<div><strong>${task.title}</strong><div class="soft small">${task.detail}</div></div>
							<div class="due">${due(task.due)}</div>
							<a class="btn" href="${jobLink(task)}" aria-label="${task.title}">${VERBS[task.kind]}</a></li>`)}</ul>`
							: html`<p class="lead">New quote requests, orders and reminders will show up here.</p>`}
						${data.tasks.length > shown.length ? html`<p class="soft small" style="margin-top:12px">And ${data.tasks.length - shown.length} more in the sections on the menu.</p>` : ""}
					</section>
					${data.deliveries.length ? html`<section><h2>Next deliveries</h2><table class="stack"><thead><tr><th>Order</th><th>Deliver by</th><th>Progress</th></tr></thead><tbody>
						${data.deliveries.map((row) => html`<tr class="row"><td><a href="${path("orders", row.name)}">${row.name}</a><div class="soft">${row.items}</div></td>
							<td data-label="Deliver by">${due(row.date)}</td><td class="mid track-cell">${track(row.progress)}</td></tr>`)}
					</tbody></table></section>` : ""}
				</div>
				<div class="aside">
					${data.money ? moneyPanel(data.money) : ""}
					${data.on_time ? html`<section><h2>On-time delivery</h2><p class="sum">${data.on_time.percent}%</p>
						<p class="soft small">of ${plural(data.on_time.count, "item")} received in the last 12 months</p></section>` : ""}
					${data.messages.length ? html`<section><h2>From your buyer</h2><ul class="msgs">${data.messages.map((row) => html`<li>
						<a href="${threadLink(row)}">${threadName(row)}</a>
						<p>${row.message}</p><span class="soft small">${row.sender_name}, ${date(row.creation)}</span></li>`)}</ul></section>` : ""}
				</div></div>`;
		},

		async rfqs(name) {
			if (name) return rfqPage(name);
			const rows = await get("rfq.list_rfqs");
			return html`<div class="head"><h1>Quote requests</h1></div>
				${rows.length ? html`<table class="stack"><thead><tr><th>Request</th><th>Items</th><th>Needed by</th><th>Your quote</th><th>Status</th></tr></thead><tbody>
				${rows.map((row) => html`<tr class="row"><td><a href="${path("rfqs", row.name)}">${row.name}</a><div class="soft">${row.company}</div></td>
					<td>${items(row)}</td><td data-label="Needed by">${row.status === "Open" ? due(row.required_by) : date(row.required_by)}</td>
					<td data-label="Your quote">${row.quotation ? money(row.quotation.grand_total, row.quotation.currency) : "None"}</td>
					<td data-label="Status">${tag(row.status)}</td></tr>`)}
				</tbody></table>` : empty("No quote requests yet", "When a buyer asks you for prices, the request appears here.")}`;
		},

		async orders(name, action) {
			if (action === "ship") return shipPage(name);
			if (action === "work") return workPage(name);
			if (action === "invoice") return invoiceForm(name);
			if (name) return orderPage(name);
			const { view = "open", search = "" } = query();
			if (express && view === "board") return orderBoard();
			const first = await get("orders.list_orders", { view, search });
			const row = (order) => html`<tr class="row"><td><a href="${path("orders", order.name)}">${order.name}</a><div class="soft">${date(order.transaction_date)}</div></td>
				<td>${items(order)}</td><td data-label="Deliver by">${order.next_delivery ? due(order.next_delivery) : date(order.schedule_date)}</td>
				<td class="mid track-cell">${track(order.progress)}</td>
				<td data-label="Value" class="num">${money(order.grand_total, order.currency)}</td><td data-label="Status">${orderStatus(order)}</td></tr>`;
			after(() => {
				if ($("#find")) $("#find").addEventListener("submit", (event) => {
					event.preventDefault();
					const text = new FormData(event.target).get("search").trim();
					location.hash = `${path("orders")}?view=${text ? "all" : "open"}&search=${encodeURIComponent(text)}`;
				});
				more("orders.list_orders", { view, search }, first, row);
			});
			return html`<div class="head"><h1>Orders</h1></div>
				<div class="bar">${orderTabs(view)}
				${modern && !search ? "" : html`<form id="find" role="search"><input name="search" type="search" placeholder="Find an order number" aria-label="Find an order number" value="${search}"></form>`}</div>
				${first.rows.length ? html`<table class="stack"><thead><tr><th>Order</th><th>Items</th><th>Deliver by</th><th>Progress, confirmed to paid</th><th class="num">Value</th><th>Status</th></tr></thead>
				<tbody id="rows">${first.rows.map(row)}</tbody></table>${moreButton(first)}`
				: search ? empty(`No order matches “${search}”`, "Check the number, or look under All.") : empty("No orders here", "New purchase orders appear as soon as the buyer releases them.")}`;
		},

		async shipments(name, action) {
			if (name && action === "slip") return packingSlip(name);
			const rows = await get("orders.list_shipments");
			after(bindCancelShipment);
			return html`<div class="head"><div><h1>Shipments</h1><p class="lead">To send a new shipment notice, open the order and choose “Ship goods”.</p></div></div>
				${rows.length ? shipmentTable(rows, true) : empty("No shipments yet", "Your shipment notices and their status will be listed here.")}`;
		},

		async invoices(name) {
			if (name) return invoicePage(name);
			const { view = "all" } = query();
			const first = await get("billing.list_invoices", { view });
			const row = (invoice) => html`<tr class="row"><td><a href="${path("invoices", invoice.name)}">${invoice.bill_no || invoice.name}</a><div class="soft">${invoice.bill_no ? invoice.name : ""}</div></td>
				<td data-label="Date">${date(invoice.bill_date || invoice.posting_date)}</td>
				<td data-label="Payment expected">${invoice.payment ? html`<div>${payWhen(invoice.payment)}<div class="soft">${payNote(invoice.payment)}</div></div>` : ""}</td>
				<td data-label="Total" class="num">${money(invoice.grand_total, invoice.currency)}</td>
				<td data-label="Unpaid" class="num">${invoice.state === "Under review" ? "" : money(invoice.outstanding_amount, invoice.party_account_currency)}</td>
				<td data-label="Status">${tag(invoice.state)}</td></tr>`;
			after(() => more("billing.list_invoices", { view }, first, row));
			return html`<div class="head"><div><h1>Invoices</h1>${can.allow_invoices ? html`<p class="lead">To submit a new invoice, open the order and choose “Submit invoice”.</p>` : ""}</div></div>
				<div class="bar">${tabs(view, [["all", "All"], ["review", "Under review"], ["unpaid", "Unpaid"], ["paid", "Paid"]], "invoices")}</div>
				${first.rows.length ? html`<table class="stack"><thead><tr><th>Invoice</th><th>Date</th><th>Payment expected</th><th class="num">Total</th><th class="num">Unpaid</th><th>Status</th></tr></thead>
				<tbody id="rows">${first.rows.map(row)}</tbody></table>${moreButton(first)}` : empty("No invoices here", "Invoices you submit are listed with their payment status.")}`;
		},

		async payments() {
			if (query().view === "statement") return statementPage();
			if (query().view === "upcoming") return upcomingPage();
			const first = await get("billing.list_payments");
			const row = (payment) => html`<tr><td>${payment.reference_no || payment.name}<div class="soft">${payment.mode_of_payment}</div></td><td data-label="Paid on">${date(payment.posting_date)}</td>
				<td data-label="For">${payment.references.map((ref) => ref.reference_doctype === "Purchase Invoice"
					? html`<div><a href="${path("invoices", ref.reference_name)}">${ref.bill_no || ref.reference_name}</a></div>`
					: ref.reference_doctype === "Purchase Order" ? html`<div>Advance for <a href="${path("orders", ref.reference_name)}">${ref.reference_name}</a></div>`
					: html`<div>${ref.reference_name}</div>`)}${payment.references.length ? "" : "On account"}</td>
				<td data-label="Amount" class="num">${money(payment.received_amount, payment.currency)}</td></tr>`;
			after(() => more("billing.list_payments", {}, first, row));
			return html`<div class="head"><h1>Payments</h1></div><div class="bar">${paymentTabs("list")}</div>
				${first.rows.length ? html`<table class="stack"><thead><tr><th>Reference</th><th>Paid on</th><th>For</th><th class="num">Amount</th></tr></thead>
				<tbody id="rows">${first.rows.map(row)}</tbody></table>${moreButton(first)}` : empty("No payments yet", "Payments made to you appear here with the invoices they cover.")}`;
		},

		async documents() {
			const data = await get("account.list_documents");
			after(() => {
				const button = $("#add");
				if (button) button.addEventListener("click", () => ask({
					title: "Upload document",
					button: "Upload document",
					body: html`${field("document_type", "Document type", html`<select id="f-document_type" name="document_type" required>
						<option value="">Choose one</option>${data.types.map((type) => html`<option>${type}</option>`)}</select>`)}
						${input("document_number", "Document number")}${input("expiry_date", "Valid until", { type: "date", min: boot.today, hint: "Leave empty if it does not expire" })}${upload("File", true)}`,
					action: async (values, form, file) => {
						await post("account.upload_document", values, file);
						await done("Document uploaded");
					},
				}));
			});
			const expiry = (row) => !row.expiry_date ? "Does not expire" : daysFromToday(row.expiry_date) < 0
				? html`<span class="late">Expired ${date(row.expiry_date)}</span>` : date(row.expiry_date);
			return html`<div class="head"><div><h1>Documents</h1><p class="lead">Certificates and registrations your buyer keeps on file. You get a reminder before one expires.</p></div>
				${can.allow_documents ? html`<button class="btn main" id="add">Upload document</button>` : ""}</div>
				${express && data.rows.length ? html`<div class="cards">${data.rows.map((row) => {
					const left = row.expiry_date ? daysFromToday(row.expiry_date) : null;
					return html`<article class="card"><div class="top">${icon("document")}${tag(row.status)}</div><h2>${row.document_type}</h2><p class="soft">${row.document_number || "No number"}</p>
						<div class="life ${left !== null && left <= 30 ? "short" : ""}"><span class="meter"><i style="width:${left === null ? 100 : Math.max(Math.min((100 * left) / 365, 100), 3)}%"></i></span><span>${left === null ? "Does not expire" : left < 0 ? `Expired ${date(row.expiry_date)}` : `Valid until ${date(row.expiry_date)}`}</span></div>
						${row.reviewer_note ? html`<p class="small">Buyer: ${row.reviewer_note}</p>` : ""}<div class="small">${files(row.files)}</div></article>`;
				})}</div>` : data.rows.length ? html`<table class="stack"><thead><tr><th>Document</th><th>Valid until</th><th>File</th><th>Status</th></tr></thead><tbody>
				${data.rows.map((row) => html`<tr><td>${row.document_type}<div class="soft">${row.document_number}</div></td><td data-label="Valid until">${expiry(row)}</td>
					<td data-label="File">${files(row.files)}</td><td data-label="Status"><div>${tag(row.status)}${row.reviewer_note ? html`<div class="soft">${row.reviewer_note}</div>` : ""}</div></td></tr>`)}
				</tbody></table>` : empty("No documents yet", "Upload your tax registration first; most buyers need it before paying.")}`;
		},

		async company() {
			const [data, whatsapp] = await Promise.all([get("account.get_profile"), boot.whatsapp ? get("alerts.get_whatsapp") : null]);
			if (whatsapp) after(() => bindWhatsapp(whatsapp));
			after(() => $("#change").addEventListener("click", () => ask({
				title: "Ask to change details",
				text: "Your buyer checks every change before it takes effect. For bank details, attach a cancelled cheque or bank letter.",
				button: "Send request",
				body: html`${field("request_type", "What should change", html`<select id="f-request_type" name="request_type" required>
					${["Address", "Contact Person", "Bank Details", "Tax ID", "Other"].map((type) => html`<option>${type}</option>`)}</select>`)}
					${textarea("details", "New details", { required: true, hint: "Write the full new address, account or contact" })}${upload("Proof", false)}`,
				action: async (values, form, file) => {
					await post("account.request_detail_change", values, file);
					await done("Request sent");
				},
			})));
			return html`<div class="head"><div><h1>${data.supplier_name}</h1><p class="lead">What your buyer has on record for you.</p></div><button class="btn main" id="change">Ask to change details</button></div>
				<section ${data.address || data.tax_id || data.email || data.phone || data.payment_terms || data.banks.length ? "" : html`hidden`}><dl class="facts">${fact("Address", data.address)}${fact("Tax ID", data.tax_id)}${fact("Email", data.email)}${fact("Phone", data.phone)}${fact("Payment terms", data.payment_terms)}
				${data.banks.map((bank) => fact("Bank account", `${bank.bank || ""}\n${bank.account_name || ""} ${bank.number || ""}\n${bank.branch_code || ""}`.trim()))}</dl></section>
				${whatsapp ? whatsappPanel(whatsapp) : ""}
				<section><h2>People with access</h2><ul>${data.users.map((user) => html`<li>${user.full_name} <span class="soft">${user.email}</span></li>`)}</ul>
				<p class="soft small" style="margin-top:8px">To add or remove someone, ask your buyer.</p></section>
				${data.requests.length ? html`<section><h2>Your change requests</h2><table class="stack"><thead><tr><th>Change</th><th>New details</th><th>Sent</th><th>Status</th></tr></thead><tbody>
				${data.requests.map((row) => html`<tr><td>${row.request_type}</td><td class="pre">${row.details}</td><td data-label="Sent">${date(row.creation)}</td>
					<td data-label="Status"><div>${tag(row.status)}${row.reviewer_note ? html`<div class="soft">${row.reviewer_note}</div>` : ""}</div></td></tr>`)}</tbody></table></section>` : ""}`;
		},
	};

	// ---------- WhatsApp alerts ----------

	const whatsappPanel = (data) => html`<section class="wa ${data.enabled ? "on" : ""}">${icon("messages")}<div><h2>WhatsApp alerts</h2>
		<p>${data.enabled ? html`On for <strong>${data.mobile_no}</strong>. New orders, quote requests, rejected goods and payments are sent to this number.`
			: "Get new orders, quote requests, rejected goods and payments on WhatsApp. This is only for your own login."}</p></div>
		<div class="actions"><button class="btn ${data.enabled ? "" : "main"}" id="wa-on">${data.enabled ? "Change number" : "Turn on"}</button>${data.enabled ? html`<button class="btn" id="wa-off">Turn off</button>` : ""}</div></section>`;
	function bindWhatsapp(data) {
		$("#wa-on").addEventListener("click", () => ask({
			title: "WhatsApp alerts",
			text: "By turning this on, you agree to receive alerts about your orders and payments on this number. You can turn it off here at any time.",
			body: input("mobile_no", "Your WhatsApp number", { required: true, value: data.mobile_no, hint: "With country code, such as +91 98765 43210" }),
			button: data.enabled ? "Save number" : "Turn on alerts",
			action: async (values) => {
				await post("alerts.save_whatsapp", { enabled: 1, mobile_no: values.mobile_no });
				await done("WhatsApp alerts are on");
			},
		}));
		if ($("#wa-off")) $("#wa-off").addEventListener("click", async (event) => {
			event.target.disabled = true;
			try {
				await post("alerts.save_whatsapp", { enabled: 0 });
				await done("WhatsApp alerts are off");
			} catch (problem) {
				event.target.disabled = false;
				toast(problem.message);
			}
		});
	}

	/** Fusion: money, delivery and the latest message, side by side. */
	const facts3 = (data) => html`<div class="strip">${data.money ? moneyPanel(data.money) : ""}
		${data.on_time ? html`<section><h2>On-time delivery</h2><p class="sum">${data.on_time.percent}%</p><p class="soft small">of ${plural(data.on_time.count, "item")} received in the last 12 months</p></section>` : ""}
		${data.messages.length ? html`<section><h2>From your buyer</h2><p>${data.messages[0].message}</p><p class="small"><a href="${threadLink(data.messages[0])}">${threadName(data.messages[0])}</a></p></section>` : ""}</div>`;

	/** Fusion: the most urgent job, tiles to jump between kinds, then every order on its own lane. */
	async function fusionHome(data) {
		const page = await get("orders.list_orders", { view: "open" });
		const tasks = data.tasks;
		const kinds = [["quote", "To quote"], ["confirm", "To confirm"], ["ship", "To ship"], ...serviceKind(tasks), ["invoice", "To invoice"], ["document", "To renew"]];
		const say = { quote: "Send your prices", confirm: "Confirm this order", ship: "Ship these goods", service: "Report your finished work", invoice: "Send your invoice", document: "Renew this document" };
		const progress = Object.fromEntries([...page.rows, ...data.deliveries].map((row) => [row.name, row.progress]));
		const urgent = (row) => (row.next_delivery ? String(row.next_delivery) : "9999");
		const rows = [...page.rows].sort((a, b) => urgent(a).localeCompare(urgent(b))).slice(0, 7);
		const todo = Object.fromEntries([...tasks].reverse().map((task) => [task.name, task]));
		const others = tasks.filter((task) => ["quote", "document"].includes(task.kind));
		let at = 0;
		const card = () => {
			const task = tasks[at];
			return html`<div class="job"><p class="step-of">${at + 1} of ${tasks.length} waiting on you</p><h1>${say[task.kind]}</h1><p class="which"><strong>${task.name}</strong> ${task.detail}</p>
				${task.due ? html`<p class="when">${due(task.due)}</p>` : ""}
				<div class="actions"><a class="btn main" href="${jobLink(task)}">${VERBS[task.kind]} now</a>${tasks.length > 1 ? html`<button class="btn" type="button" id="later">Show the next one</button>` : ""}</div></div>
				<div class="view">${progress[task.name] ? road(progress[task.name]) : html`<div class="disc" data-kind="${task.kind}">${icon(task.kind)}</div>`}</div>`;
		};
		const draw = () => {
			$("#now").innerHTML = String(card());
			for (const tile of $$("[data-jump]")) tile.setAttribute("aria-pressed", tile.dataset.jump === tasks[at].kind);
			if ($("#later")) $("#later").addEventListener("click", () => { at = (at + 1) % tasks.length; draw(); $("#later").focus(); });
		};
		after(() => {
			if (!tasks.length) return;
			draw();
			for (const tile of $$("[data-jump]")) tile.addEventListener("click", () => { at = tasks.findIndex((task) => task.kind === tile.dataset.jump); draw(); });
		});
		return html`<div class="hero" id="now" aria-live="polite">${tasks.length ? "" : html`<div class="job"><h1>You are all done</h1><p class="which">New requests and orders will show up here.</p></div>`}</div>
			${boot.welcome ? html`<div class="note pre">${boot.welcome}</div>` : ""}
			${tasks.length ? html`<div class="kinds ${kinds.length > 5 ? "six" : ""}" role="group" aria-label="Show the first job of a kind">${kinds.map(([kind, label]) => {
				const count = tasks.filter((task) => task.kind === kind).length;
				return html`<button type="button" data-jump="${kind}" data-kind="${kind}" aria-pressed="false" ${count ? "" : html`disabled`}>${icon(kind)}<strong>${count}</strong><span>${label}</span></button>`;
			})}</div>` : ""}
			${rows.length ? html`<section class="lanes"><div class="top"><h2>Your orders on the road</h2><a href="${path("orders")}">${page.rows.length > rows.length ? "See all" : "Open the list"}</a></div>
				<div class="stages" aria-hidden="true"><span></span><div>${STAGES.map(([, label]) => html`<b>${label}</b>`)}</div><span></span></div>
				${rows.map((row, i) => lane(row, i, todo[row.name]))}</section>` : ""}
			${others.length ? html`<section><h2>Also waiting on you</h2><div class="chips">${others.map((task) => html`<a href="${jobLink(task)}" data-kind="${task.kind}">${icon(task.kind)}<span><strong>${task.title}</strong><small>${due(task.due)}</small></span></a>`)}</div></section>` : ""}
			${facts3(data)}`;
	}
	function lane(row, i, task) {
		// services skip shipping, so place the truck on the full set of columns
		let at = 0;
		let before = 0;
		STAGES.forEach(([key], n) => {
			const done = row.progress[key];
			if (done === null) return;
			if (done > 0) at = before + ((n - before) * done) / 100;
			before = n;
		});
		const late = row.next_delivery && daysFromToday(row.next_delivery) < 0;
		return html`<div class="line ${late ? "behind" : ""}" style="--at:${at / (STAGES.length - 1)};--n:${i}"><a href="${path("orders", row.name)}"><strong>${row.name}</strong><span>${items(row)}</span></a>
			<div class="asphalt" role="img" aria-label="${inWords(row.progress)}"><i></i>${TRUCK}</div>
			<div class="end">${row.next_delivery ? html`<small>${due(row.next_delivery)}</small>` : ""}${task ? html`<a class="btn" href="${jobLink(task)}" aria-label="${task.title}">${VERBS[task.kind]}</a>` : html`<span class="soft small">With the buyer</span>`}</div></div>`;
	}

	/** Fusion: the search box on every page finds waiting jobs, pages and orders while you type. */
	let waiting = [];
	function bindCommand() {
		const box = $("#jump input");
		const list = $("#found");
		const places = [...NAV.map(([key, label]) => [key, label, path(key)]), ["orders", "Order board", `${path("orders")}?view=board`], ...(can.allow_statement ? [["payments", "When will I get paid", `${path("payments")}?view=upcoming`], ["payments", "Statement of account", `${path("payments")}?view=statement`]] : [])];
		let picked = 0;
		const find = (text) => {
			const words = text.toLowerCase().split(/\s+/).filter(Boolean);
			const fits = (row) => words.every((word) => `${row.title} ${row.detail}`.toLowerCase().includes(word));
			const jobs = waiting.map((task) => ({ picture: task.kind, title: task.title, detail: task.detail, due: task.due, link: jobLink(task), verb: VERBS[task.kind] })).filter(fits);
			if (!words.length) return jobs.slice(0, 5);
			return [...jobs.slice(0, 5), ...places.map(([picture, title, link]) => ({ picture, title, detail: "", link, verb: "Open" })).filter(fits).slice(0, 4),
				{ picture: "search", title: `Search all orders for “${text}”`, detail: "", link: `${path("orders")}?view=all&search=${encodeURIComponent(text)}`, verb: "Search" }];
		};
		const show = () => {
			const rows = find(box.value.trim());
			picked = Math.min(picked, Math.max(rows.length - 1, 0));
			list.innerHTML = toMarkup(rows.map((row, i) => html`<li role="option" id="found-${i}" aria-selected="${i === picked}"><a tabindex="-1" href="${row.link}" data-kind="${row.picture}">${icon(row.picture)}<span><strong>${row.title}</strong>${row.detail ? html`<small>${row.detail}</small>` : ""}</span><em>${row.due ? due(row.due) : ""}</em><b>${row.verb}</b></a></li>`));
			list.hidden = !rows.length;
			box.setAttribute("aria-expanded", !list.hidden);
			if (rows.length) box.setAttribute("aria-activedescendant", `found-${picked}`);
			else box.removeAttribute("aria-activedescendant");
		};
		const close = () => { list.hidden = true; box.setAttribute("aria-expanded", false); box.removeAttribute("aria-activedescendant"); };
		box.addEventListener("focus", () => { picked = 0; show(); });
		box.addEventListener("input", () => { picked = 0; show(); });
		box.addEventListener("blur", () => setTimeout(close, 150));
		box.addEventListener("keydown", (event) => {
			const count = $$("li", list).length;
			if (event.key === "Escape") { box.value = ""; close(); box.blur(); }
			if (!count || !["ArrowDown", "ArrowUp"].includes(event.key)) return;
			event.preventDefault();
			picked = (picked + (event.key === "ArrowDown" ? 1 : count - 1)) % count;
			show();
		});
		list.addEventListener("mousedown", (event) => event.preventDefault()); // keeps the list open until the click lands
		list.addEventListener("click", () => { box.value = ""; box.blur(); close(); });
		$("#jump").addEventListener("submit", (event) => {
			event.preventDefault();
			const link = $(`#found-${picked} a`);
			if (!link || list.hidden) return;
			location.hash = link.getAttribute("href");
			box.value = "";
			box.blur();
			close();
		});
		document.addEventListener("keydown", (event) => {
			if (event.key !== "/" || event.ctrlKey || event.metaKey || event.target.closest("input, textarea, select, dialog")) return;
			event.preventDefault();
			box.focus();
		});
	}

	/** The tile for service work, only for suppliers who have some. */
	const serviceKind = (tasks) => (tasks.some((task) => task.kind === "service") ? [["service", "To report"]] : []);
	const taskFilters = (tasks) => html`<div class="kinds ${serviceKind(tasks).length ? "six" : ""}" role="group" aria-label="Show only">${[
		["quote", "To quote"], ["confirm", "To confirm"], ["ship", "To ship"], ...serviceKind(tasks), ["invoice", "To invoice"], ["document", "To renew"],
	].map(([kind, label]) => {
		const count = tasks.filter((task) => task.kind === kind).length;
		return html`<button type="button" data-show="${kind}" aria-pressed="false" ${count ? "" : html`disabled`}>${icon(kind)}<strong>${count}</strong><span>${label}</span></button>`;
	})}</div>`;
	function bindTaskFilters() {
		for (const button of $$("[data-show]")) button.addEventListener("click", () => {
			const on = button.getAttribute("aria-pressed") !== "true";
			for (const other of $$("[data-show]")) other.setAttribute("aria-pressed", on && other === button);
			for (const row of $$(".tasks li")) row.hidden = on && row.dataset.kind !== button.dataset.show;
		});
	}

	function moneyPanel(data) {
		const key = [["overdue", "Overdue"], ["soon", "Due in 30 days"], ["later", "Due later"]];
		const review = data.under_review
			? html`<p class="small" style="margin-top:10px"><a href="${path("invoices")}?view=review">${plural(data.under_review, "invoice")} under review</a></p>` : "";
		const coming = data.next
			? html`<p class="next-pay"><a href="${path("payments")}?view=upcoming">${data.next.planned ? "Next payment" : "Next due"} ${date(data.next.date)}</a><strong>${money(data.next.amount, data.next.currency)}</strong></p>` : "";
		if (!data.balances.length) return html`<section><h2>Unpaid invoices</h2><p class="soft">Nothing outstanding.</p>${review}</section>`;
		return html`<section><h2>Unpaid invoices</h2>${data.balances.map((row) => {
			const positive = key.reduce((sum, [name]) => sum + Math.max(row[name], 0), 0);
			return html`<p class="sum">${money(row.overdue + row.soon + row.later, row.currency)}</p>
				<div class="split" aria-hidden="true">${key.map(([name]) => row[name] > 0 ? html`<i class="${name}" style="width:${(100 * row[name]) / positive}%"></i>` : "")}</div>
				<ul class="key">${key.map(([name, label]) => row[name] ? html`<li><span><i class="${name}"></i>${label}</span><span>${money(row[name], row.currency)}</span></li>` : "")}</ul>`;
		})}${coming}${review}</section>`;
	}

	// ---------- quote ----------

	async function rfqPage(name) {
		const [data, chat] = await Promise.all([
			get("rfq.get_rfq", { name }),
			get("account.get_messages", { doctype: "Request for Quotation", name }),
		]);
		const quote = data.quotation;
		const editable = can.allow_quotations && (!quote || quote.editable);
		const currency = quote ? quote.currency : data.currency;
		const nextMonth = new Date(Date.parse(boot.today) + 30 * 864e5).toISOString().slice(0, 10);

		const cell = (row, name, value, label, extra = "") => html`<input type="number" inputmode="decimal" min="0" step="any" data-field="${name}" value="${value ?? ""}" aria-label="${label} for ${row.item_name}" ${extra}>`;
		const lines = data.items.map((row) => html`<tr data-item="${row.name}">
			<td><strong>${row.item_name}</strong>${codes(row)}
				${row.description && row.description !== row.item_name ? html`<div class="soft pre">${row.description}</div>` : ""}</td>
			<td data-label="Needed"><div>${number(row.qty)} ${row.uom}<div class="soft">${date(row.schedule_date)}</div></div></td>
			${editable ? html`<td data-label="You can supply">${cell(row, "qty", row.quoted_qty ?? row.qty, "Quantity")}</td><td data-label="Rate (${currency})">${cell(row, "rate", row.rate, "Rate")}</td>
				<td data-label="Lead time (days)">${cell(row, "lead_time_days", row.lead_time_days || "", "Lead time in days")}</td>`
			: quote ? html`<td data-label="Quoted">${row.quoted_qty ? `${number(row.quoted_qty)} ${row.uom}` : "Not quoted"}</td><td data-label="Rate" class="num">${row.rate ? money(row.rate, currency) : ""}</td><td data-label="Lead time (days)">${row.lead_time_days || ""}</td>` : ""}
			${editable || quote ? html`<td data-label="Amount" class="num" data-amount>${row.rate ? money(row.rate * row.quoted_qty, currency) : ""}</td>` : ""}</tr>`);

		after(() => {
			bindMessages(chat);
			const form = $("#quote");
			if (form) {
				const total = () => {
					let sum = 0;
					for (const row of $$("tr[data-item]")) {
						const amount = $("[data-field=qty]", row).value * $("[data-field=rate]", row).value;
						$("[data-amount]", row).textContent = amount ? money(amount, currency) : "";
						sum += amount;
					}
					$("#total").textContent = money(sum, currency);
				};
				form.addEventListener("input", total);
				total();
				bindQuoteSheet(name, data.items, currency, total);
				bindPaper(form, (values, boxes) => {
					const priced = boxes.filter((row) => row.rate > 0);
					return html`<div class="bill"><div class="from"><strong>${supplierName()}</strong><span>Quotation</span></div>
						<div class="big one"><div><span>Total before tax</span><strong>${money(priced.reduce((sum, row) => sum + row.qty * row.rate, 0), currency)}</strong></div></div>
						<div class="meterline"><span class="meter"><i style="width:${(100 * priced.length) / boxes.length}%"></i></span>${priced.length} of ${plural(boxes.length, "item")} priced</div>
						<ul>${data.items.map((row, i) => boxes[i].rate > 0 ? html`<li><span>${row.item_name}<small>${number(boxes[i].qty)} x ${money(boxes[i].rate, currency)}${boxes[i].lead_time_days ? `, ${plural(Number(boxes[i].lead_time_days), "day")}` : ""}</small></span><strong>${money(boxes[i].qty * boxes[i].rate, currency)}</strong></li>` : "")}</ul>
						${line("For", data.company)}${line("Valid until", date(values.valid_till))}${line("Your number", values.quotation_number)}</div>
						<p class="soft small">This is what the buyer compares with other offers.</p>`;
				});
				onSubmit(form, async (values, _, file) => {
					const result = await post("rfq.save_quotation", { data: { ...values, rfq: name, items: itemRows() } }, file);
					await done(`${quote ? "Quotation updated" : "Quotation sent"}: ${money(result.grand_total, result.currency)}`);
				});
			}
			const decline = $("#decline");
			if (decline) decline.addEventListener("click", () => ask({
				title: "Decline this request",
				text: "The buyer will see your reason. You can still quote later if things change.",
				body: textarea("reason", "Reason", { required: true }),
				button: "Decline request",
				action: async (values) => {
					await post("rfq.decline_rfq", { name, reason: values.reason });
					await done("Request declined", path("rfqs"));
				},
			}));
		});

		const table = html`<table class="stack"><thead><tr><th>Item</th><th>Needed</th>${editable || quote ? html`<th>${editable ? "You can supply" : "Quoted"}</th><th>Rate (${currency})</th><th>Lead time (days)</th><th class="num">Amount</th>` : ""}</tr></thead>
			<tbody>${lines}</tbody>${editable || quote ? html`<tfoot><tr><td colspan="5">Total before tax</td><td class="num" id="total">${quote ? money(quote.net_total, currency) : ""}</td></tr></tfoot>` : ""}</table>`;

		return html`<a class="back" href="${path("rfqs")}">All quote requests</a>
			<div class="head"><div><h1>${data.name}</h1><p class="lead">${data.company} asked on ${date(data.date)}. Needed by ${date(data.required_by)}.</p></div>
			${can.allow_quotations && !quote && !data.declined ? html`<button class="btn" id="decline">Decline request</button>` : tag(data.status)}</div>
			${data.declined ? html`<div class="note"><p>You declined this request: ${data.decline_reason}</p><p>Send a quotation below if you changed your mind.</p></div>` : ""}
			${quote ? html`<div class="note"><p><strong>${quote.name}</strong> ${quote.editable ? "is with the buyer. You can still change it below until they start evaluating." : "is being evaluated and can no longer be changed."}</p></div>` : ""}
			${data.message ? html`<section><h2>Message from the buyer</h2><p class="pre">${data.message}</p></section>` : ""}
			${data.files.length ? html`<section><h2>Files from the buyer</h2>${files(data.files)}</section>` : ""}
			<section><h2>${editable ? "Your quotation" : "Items"}</h2>
			${editable ? withPaper(html`<form id="quote"><div class="bar"><p class="soft">Leave the rate empty for items you do not supply.</p>
				<div class="actions"><button class="btn" type="button" id="sheet-out">Download sheet for Excel</button><button class="btn" type="button" id="sheet-in">Fill from sheet</button><input type="file" id="sheet-file" accept=".csv,text/csv" hidden></div></div>${table}
				<div class="fields" style="margin-top:28px">${input("valid_till", "Prices valid until", { type: "date", required: true, min: boot.today, value: quote ? quote.valid_till : nextMonth })}
				${input("quotation_number", "Your quotation number", { value: quote ? quote.quotation_number : "" })}
				${textarea("terms", "Notes and terms", { value: quote ? quote.terms : "", hint: "Payment, delivery or warranty terms the buyer should know" })}
				${upload("Attach your quotation", false)}</div>
				${quote ? files(quote.files) : ""}<p class="error" role="alert"></p><button class="btn main">${quote ? "Update quotation" : "Send quotation"}</button></form>`) : table}</section>
			${data.terms ? html`<section><h2>Buyer's terms</h2><p class="pre soft">${data.terms}</p></section>` : ""}
			${messages("Request for Quotation", name, chat)}`;
	}

	// ---------- order ----------

	async function orderPage(name) {
		const [data, chat] = await Promise.all([
			get("orders.get_order", { name }),
			get("account.get_messages", { doctype: "Purchase Order", name }),
		]);
		const response = data.response;
		const confirmable = data.can_respond && data.supplier_response !== "Accepted";
		const ship = can.allow_shipments && data.can_ship;
		const work = data.can_report;
		const { service } = data.progress;
		const [moving, arrived] = service ? ["Work done", "Approved"] : ["On the way", "Received"];
		const invoice = can.allow_invoices && data.can_invoice;

		after(() => {
			bindMessages(chat);
			bindCancelShipment();
			bindWithdrawReport();
			const accept = $("#accept");
			if (accept) accept.addEventListener("click", () => ask({
				title: `Confirm ${name}`,
				text: `You agree to deliver ${plural(data.items.length, "item")} for ${money(data.grand_total, data.currency)} on the dates shown.`,
				body: input("reference", "Your order reference", { hint: "Optional" }),
				button: "Confirm order",
				action: async (values) => {
					await post("orders.accept_order", { name, reference: values.reference });
					await done("Order confirmed");
				},
			}));
			const change = $("#change");
			if (change) change.addEventListener("click", () => ask({
				title: "Request a change",
				text: "Propose new delivery dates, and describe anything else such as price or quantity in the reason.",
				body: html`${data.items.filter((row) => row.received_qty < row.qty).map((row) => html`<div class="field"><label for="d-${row.name}">${row.item_name}, now ${date(row.schedule_date)}</label>
					<input type="date" id="d-${row.name}" data-line="${row.name}" min="${boot.today}" value="${row.schedule_date >= boot.today ? row.schedule_date : ""}"></div>`)}
					${textarea("reason", "Reason", { required: true })}`,
				button: "Send request",
				action: async (values, form) => {
					const rows = $$("[data-line]", form).map((box) => ({ name: box.dataset.line, date: box.value }));
					await post("orders.request_change", { data: { name, reason: values.reason, items: rows } });
					await done("Change request sent");
				},
			}));
		});

		return html`<a class="back" href="${path("orders")}">All orders</a>
			<div class="head"><div><h1>${data.name}</h1><p class="lead">${data.company}, ordered ${date(data.transaction_date)}. ${money(data.grand_total, data.currency)}</p></div>
				<div class="actions">
				${confirmable ? html`<button class="btn main" id="accept">Confirm order</button>` : ""}
				${ship ? html`<a class="btn ${confirmable ? "" : "main"}" href="${path("orders", name, "ship")}">Ship goods</a>` : ""}
				${work ? html`<a class="btn ${confirmable || ship ? "" : "main"}" href="${path("orders", name, "work")}">Report finished work</a>` : ""}
				${invoice ? html`<a class="btn ${confirmable || ship || work ? "" : "main"}" href="${path("orders", name, "invoice")}">Submit invoice</a>` : ""}
				${data.can_respond ? html`<button class="btn" id="change">Request a change</button>` : ""}
				<a class="btn" href="${pdf("Purchase Order", name)}">Download PDF</a></div></div>
			${data.status === "On Hold" ? html`<div class="note wait">The buyer has put this order on hold. Please do not ship until it is released.</div>` : ""}
			${data.supplier_response === "Change Requested" && response ? html`<div class="note wait"><p><strong>Your change request is with the buyer.</strong></p><p class="pre">${response.reason}</p>
				${response.items.map((row) => html`<p>${row.item_name}: ${date(row.current_date)} to ${date(row.proposed_date)}</p>`)}</div>` : ""}
			${data.supplier_response === "Change Declined" && response ? html`<div class="note bad"><p><strong>The buyer declined your change request.</strong> ${response.reviewer_note}</p><p>Confirm the order as it is, or send a new request.</p></div>` : ""}
			${track(data.progress, true)}
			<section><h2>Items</h2><table class="stack"><thead><tr><th>Item</th><th>Deliver by</th><th class="num">Ordered</th><th class="num">${moving}</th><th class="num">${arrived}</th><th class="num">Rate</th><th class="num">Amount</th></tr></thead><tbody>
				${data.items.map((row) => html`<tr><td><strong>${row.item_name}</strong>${codes(row)}
					${row.description && row.description !== row.item_name ? html`<div class="soft pre">${row.description}</div>` : ""}</td>
					<td data-label="Deliver by">${date(row.schedule_date)}</td><td data-label="Ordered" class="num">${number(row.qty)} ${row.uom}</td><td data-label="${moving}" class="num">${number(service ? row.reported_qty : row.in_transit)}</td>
					<td data-label="${arrived}" class="num">${number(service ? row.approved_qty : row.received_qty)}</td><td data-label="Rate" class="num">${money(row.rate, data.currency)}</td><td data-label="Amount" class="num">${money(row.amount, data.currency)}</td></tr>`)}
				</tbody><tfoot><tr><td colspan="6">Before tax</td><td class="num">${money(data.net_total, data.currency)}</td></tr>
				${data.taxes.map((tax) => html`<tr><td colspan="6">${tax.description}</td><td class="num">${money(tax.amount, data.currency)}</td></tr>`)}
				<tr><td colspan="6">Total</td><td class="num">${money(data.grand_total, data.currency)}</td></tr></tfoot></table></section>
			${data.shipments.length ? html`<section><h2>Shipments</h2>${shipmentTable(data.shipments)}</section>` : ""}
			${data.reports.length ? html`<section><h2>Finished work</h2>${reportTable(data.reports)}</section>` : ""}
			<section><h2>Delivery and payment</h2><dl class="facts">${fact("Deliver to", data.ship_to)}${fact("Bill to", data.bill_to)}
				${data.payment_schedule.length ? html`<div><dt>Payment schedule</dt>${data.payment_schedule.map((row) => html`<dd>${money(row.amount, data.currency)} by ${date(row.due_date)}</dd>`)}</div>` : ""}</dl></section>
			${data.terms ? html`<section><h2>Terms</h2><p class="pre soft">${data.terms}</p></section>` : ""}
			${messages("Purchase Order", name, chat)}`;
	}

	const shipmentTable = (rows, showOrder) => html`<table class="stack"><thead><tr><th>Shipment</th><th>Goods</th><th>Transport</th><th>Arrives</th><th>Status</th><th></th></tr></thead><tbody>
		${rows.map((row) => html`<tr><td>${row.name}${showOrder ? html`<div><a href="${path("orders", row.purchase_order)}">${row.purchase_order}</a></div>` : ""}</td>
			<td>${row.items.map((item) => html`<div>${number(item.qty)} ${item.uom} ${item.item_name}</div>`)}${files(row.files)}</td>
			<td>${row.transporter ? html`<div>${row.transporter}</div>` : ""}${row.tracking_no ? html`<div class="soft">Tracking ${row.tracking_no}</div>` : ""}${row.vehicle_no ? html`<div class="soft">Vehicle ${row.vehicle_no}</div>` : ""}${row.eway_bill_no ? html`<div class="soft">E-way bill ${row.eway_bill_no}</div>` : ""}</td>
			<td data-label="Arrives">${date(row.expected_arrival)}</td><td data-label="Status">${tag(row.status)}</td>
			<td>${row.status === "Cancelled" ? "" : html`<div><a href="${path("shipments", row.name, "slip")}">Packing slip</a></div>`}${row.can_cancel && can.allow_shipments ? html`<button class="link" data-cancel="${row.name}">Cancel</button>` : ""}</td></tr>`)}</tbody></table>`;

	function bindCancelShipment() {
		for (const button of $$("[data-cancel]")) button.addEventListener("click", () => ask({
			title: `Cancel shipment ${button.dataset.cancel}`,
			text: "Do this if the goods did not leave or the details were wrong. The quantities become available to ship again.",
			button: "Cancel shipment",
			action: async () => {
				await post("orders.cancel_shipment", { name: button.dataset.cancel });
				await done("Shipment cancelled");
			},
		}));
	}

	const supplierName = () => boot.suppliers.find((row) => row.name === supplier).supplier_name;
	const orderTabs = (view) => tabs(view, [...(express ? [["board", "Board"]] : []), ["open", "Open"], ["done", "Completed"], ["all", "All"]], "orders");

	/** Express design: open orders in columns, by what has to happen next. */
	async function orderBoard() {
		const rows = [];
		let page = { more: true };
		while (page.more && rows.length < 100) {
			page = await get("orders.list_orders", { view: "open", start: rows.length });
			rows.push(...page.rows);
		}
		const place = (row) => row.status === "On Hold" || row.supplier_response === "Change Requested" ? "buyer"
			: row.needs_confirmation || row.supplier_response === "Change Declined" ? "confirm" : row.can_ship || row.can_report ? "ship" : row.can_invoice ? "invoice"
			: !row.progress.service && row.progress.shipped > row.progress.received ? "road" : "buyer";
		const columns = [["confirm", "To confirm", "confirm"], ["ship", rows.some((row) => row.can_report) ? "To deliver" : "To ship", "ship"], ["road", "On the way", "shipments"], ["invoice", "To invoice", "invoice"], ["buyer", "With the buyer", "paid"]];
		return html`<div class="head"><h1>Orders</h1></div><div class="bar">${orderTabs("board")}</div>
			<div class="board">${columns.map(([key, label, picture]) => {
				const cards = rows.filter((row) => place(row) === key);
				return html`<div class="column"><h2>${icon(picture)}${label}<span>${cards.length}</span></h2>${cards.map((row) => html`<a class="ticket" href="${path("orders", row.name)}">
					<span class="top"><strong>${row.name}</strong>${row.next_delivery ? html`<em>${due(row.next_delivery)}</em>` : ""}</span><span class="what">${items(row)}</span>${track(row.progress)}<span class="worth">${money(row.grand_total, row.currency)}</span></a>`)}
					${cards.length ? "" : html`<p class="soft small">No orders</p>`}</div>`;
			})}</div>${page.more ? html`<p class="soft">Showing the latest 100 open orders. Use the Open tab for the rest.</p>` : ""}`;
	}

	const stepper = (box) => (express ? html`<span class="stepper"><button type="button" data-step="-1" aria-label="One less">−</button>${box}<button type="button" data-step="1" aria-label="One more">+</button></span>` : box);

	const quantityTable = (rows, available, label) => html`<table class="stack" style="margin-bottom:28px"><thead><tr><th>Item</th><th class="num">Ordered</th><th class="num">${label}</th><th class="num">Quantity</th></tr></thead><tbody>
		${rows.map((row) => html`<tr data-item="${row.name}"><td><strong>${row.item_name}</strong>${codes(row)}</td><td data-label="Ordered" class="num">${number(row.qty)} ${row.uom}</td>
			<td data-label="${label}" class="num">${number(row[available])}</td><td data-label="Quantity" class="num">${stepper(html`<input type="number" inputmode="decimal" min="0" step="any" max="${row[available]}" data-field="qty" value="${row[available]}" aria-label="Quantity of ${row.item_name}">`)}</td></tr>`)}</tbody></table>`;

	async function shipPage(name) {
		const data = await get("orders.get_order", { name });
		const rows = data.items.filter((row) => row.to_ship > 0);
		const back = html`<a class="back" href="${path("orders", name)}">Back to ${name}</a>`;
		if (!rows.length || !data.can_ship) return html`${back}<h1>Ship goods</h1>${data.progress.service || data.progress.shipped === null ? empty("Nothing to ship on this order", data.can_report ? "It is for services, so there are no goods to send. When the work is done, use “Report finished work” on the order page." : "It is for services, so there are no goods to send.") : empty("Nothing left to ship", "Everything on this order is received or on its way.")}`;
		after(() => {
			onSubmit($("#ship"), async (values, _, file) => {
				await post("orders.create_shipment", { data: { ...values, order: name, items: itemRows() } }, file);
				await done("Shipment notice sent", path("orders", name));
			});
			bindPaper($("#ship"), (values, boxes) => html`<div class="notice"><div class="band">${TRUCK}<span>Shipment notice</span></div>
				<div class="to"><span>Deliver to</span><strong>${data.company}</strong><p class="pre">${data.ship_to}</p></div>
				<div class="big"><div><span>Leaves</span><strong>${date(values.dispatch_date) || "Pick a date"}</strong></div><div><span>Arrives</span><strong>${date(values.expected_arrival) || "Pick a date"}</strong></div></div>
				<ul>${rows.map((row, i) => boxes[i].qty > 0 ? html`<li><span>${row.item_name}</span><strong>${number(boxes[i].qty)} ${row.uom}</strong></li>` : "")}</ul>
				${line("Order", name)}${line("Transporter", values.transporter)}${line("Tracking / LR no.", values.tracking_no)}${line("Vehicle", values.vehicle_no)}${line("Packages", values.packages)}</div>
				<p class="soft small">This is what the buyer's store will see.</p>`);
		});
		return html`${back}<div class="head"><div><h1>Ship goods for ${name}</h1><p class="lead">The buyer is told what is coming and when, so the warehouse is ready to receive it.</p></div></div>
			${withPaper(html`<form id="ship">${step(1, "What is leaving")}${quantityTable(rows, "to_ship", "Left to ship")}
			<div class="fields">${step(2, "When")}${input("dispatch_date", "Dispatch date", { type: "date", required: true, value: boot.today })}${input("expected_arrival", "Expected arrival", { type: "date", required: true, min: boot.today })}
			${step(3, "How it travels")}${input("supplier_delivery_note", "Delivery challan / note no.")}${input("transporter", "Transporter")}${input("tracking_no", "Tracking / LR no.")}${input("vehicle_no", "Vehicle no.")}${input("eway_bill_no", "E-way bill no.")}${input("packages", "Number of packages", { type: "number", min: "0" })}
			${step(4, "Papers and remarks")}${textarea("remarks", "Remarks")}${upload("Challan or packing list", false)}</div>
			<p class="error" role="alert"></p><button class="btn main">Send shipment notice</button></form>`)}`;
	}

	// ---------- finished work on service orders ----------

	const reportTable = (rows) => html`<table class="stack"><thead><tr><th>Report</th><th>Work</th><th>Finished on</th><th>Status</th><th></th></tr></thead><tbody>
		${rows.map((row) => html`<tr><td>${row.name}${row.location ? html`<div class="soft">${row.location}</div>` : ""}</td>
			<td>${row.items.map((item) => html`<div>${number(item.qty)} ${item.uom} ${item.item_name}</div>`)}<div class="soft pre">${row.remarks}</div>${files(row.files)}</td>
			<td data-label="Finished on">${date(row.finished_on)}</td>
			<td data-label="Status"><div>${tag(row.status)}${row.reviewer_note ? html`<div class="soft pre">${row.reviewer_note}</div>` : ""}</div></td>
			<td>${row.status === "Pending Review" && can.allow_service_reports ? html`<button class="link" data-withdraw="${row.name}">Withdraw</button>` : ""}</td></tr>`)}</tbody></table>`;

	function bindWithdrawReport() {
		for (const button of $$("[data-withdraw]")) button.addEventListener("click", () => ask({
			title: `Withdraw ${button.dataset.withdraw}`,
			text: "Do this if something in the report was wrong. You can then send a new one.",
			button: "Withdraw report",
			action: async () => {
				await post("services.cancel_report", { name: button.dataset.withdraw });
				await done("Report withdrawn");
			},
		}));
	}

	async function workPage(name) {
		const data = await get("orders.get_order", { name });
		const rows = data.items.filter((row) => row.to_report > 0);
		const back = html`<a class="back" href="${path("orders", name)}">Back to ${name}</a>`;
		if (!rows.length || !data.can_report) return html`${back}<h1>Report finished work</h1>${empty("No work left to report", "Everything on this order is reported, or it has no services.")}`;
		const sentBack = data.reports[0] && data.reports[0].status === "Rejected" ? data.reports[0] : null;
		after(() => {
			const chosen = () => [...$("#f-file").files];
			onSubmit($("#work"), async (values) => {
				const large = chosen().find((file) => file.size > boot.max_mb * 1024 * 1024);
				if (large) throw new Error(`${large.name} is larger than ${boot.max_mb} MB.`);
				if (chosen().length > 5) throw new Error("Attach up to 5 files.");
				await post("services.create_report", { data: { ...values, order: name, items: itemRows() } }, chosen());
				await done("Report sent. You can invoice once the buyer approves it.", path("orders", name));
			});
			bindPaper($("#work"), (values, boxes) => html`<div class="notice"><div class="band">${icon("service")}<span>Work report</span></div>
				<div class="to"><span>For</span><strong>${data.company}</strong></div>
				<div class="big"><div><span>Started</span><strong>${date(values.started_on) || "Not filled in"}</strong></div><div><span>Finished</span><strong>${date(values.finished_on) || "Pick a date"}</strong></div></div>
				<ul>${rows.map((row, i) => boxes[i].qty > 0 ? html`<li><span>${row.item_name}</span><strong>${number(boxes[i].qty)} ${row.uom}</strong></li>` : "")}</ul>
				${line("Order", name)}${line("Place of work", values.location)}${line("Files", $("#f-file") && chosen().length ? plural(chosen().length, "file") : "")}</div>
				<p class="soft small">This is what the buyer will check.</p>`);
		});
		return html`${back}<div class="head"><div><h1>Report finished work for ${name}</h1><p class="lead">The buyer checks and approves it. After that you can send your invoice.</p></div></div>
			${sentBack ? html`<div class="note bad"><p><strong>The buyer sent back your last report.</strong></p><p class="pre">${sentBack.reviewer_note}</p></div>` : ""}
			${withPaper(html`<form id="work">${step(1, "What is finished")}${quantityTable(rows, "to_report", "Left to report")}
			<div class="fields">${step(2, "When and where")}${input("started_on", "Work started", { type: "date", max: boot.today })}${input("finished_on", "Work finished", { type: "date", required: true, value: boot.today, max: boot.today })}${input("location", "Place of work", { hint: "Site, plant or department" })}
			${step(3, "Proof")}${textarea("remarks", "What was done", { required: true })}${upload("Photos or signed report", false, `Up to 5 files. PDF, image, Word or Excel, ${boot.max_mb} MB each`, true)}</div>
			<p class="error" role="alert"></p><button class="btn main">Send work report</button></form>`)}`;
	}

	// ---------- when will I get paid ----------

	const payWhen = (payment) => !payment ? "" : payment.held ? "On hold" : payment.late ? `Was expected ${date(payment.date)}` : date(payment.date);
	const payNote = (payment) => !payment || payment.held ? "" : payment.planned ? "Planned by accounts" : "Due date";

	/** Four steps from sending an invoice to the money arriving. */
	function payStages(data) {
		const review = data.state === "Under review";
		const paid = data.state === "Paid";
		const last = data.payments[data.payments.length - 1];
		const pay = data.payment;
		const steps = [
			["invoices", "Received", date(data.creation), true],
			["confirmed", "Checked and approved", review ? "Being checked" : "Done", !review],
			["calendar", pay && pay.planned ? "Payment planned" : "Payment date", review ? "Set after approval" : paid ? "Done" : payWhen(pay), paid || Boolean(pay && !pay.held)],
			["payments", "Paid", paid ? (last ? date(last.posting_date) : "Done") : data.state === "Partly paid" ? "Partly paid" : "Not yet", paid],
		];
		const now = steps.findIndex(([, , , finished]) => !finished);
		return html`<section><h2>When will I get paid?</h2><ol class="paysteps">${steps.map(([picture, label, text, finished], i) => html`<li class="${finished ? "finished" : i === now ? "now" : ""}" ${i === now ? html`aria-current="step"` : ""}>
			<b>${icon(picture)}</b><strong>${label}</strong><span>${text}</span></li>`)}</ol>
			${pay && pay.held ? html`<p class="paynote">The buyer has put this payment on hold. Send a message below to ask why.</p>`
				: pay && pay.late ? html`<p class="paynote">This payment is late. Send a message below to ask for a new date.</p>`
				: pay && !pay.planned ? html`<p class="soft small paynote">This is the due date. Accounts may set an exact payment date later.</p>` : ""}</section>`;
	}

	async function upcomingPage() {
		const { rows, review } = await get("billing.get_upcoming");
		const groups = [["late", "Late"], ["week", "In the next 7 days"], ["month", "In the next 30 days"], ["later", "Later"], ["held", "On hold"]];
		const place = ({ payment }) => payment.held ? "held" : payment.late ? "late" : !payment.date ? "later" : daysFromToday(payment.date) <= 7 ? "week" : daysFromToday(payment.date) <= 30 ? "month" : "later";
		const totals = (list, amount, currency) => {
			const sums = {};
			for (const row of list) sums[row[currency]] = (sums[row[currency]] || 0) + row[amount];
			return Object.entries(sums).map(([code, sum]) => money(sum, code)).join(" + ");
		};
		return html`<div class="head"><div><h1>Payments</h1><p class="lead">When each invoice is expected to be paid.</p></div></div><div class="bar">${paymentTabs("upcoming")}</div>
			${groups.map(([key, label]) => {
				const own = rows.filter((row) => place(row) === key);
				return own.length ? html`<section class="paygroup pay-${key}"><div class="top"><h2>${label}</h2><strong>${totals(own, "outstanding_amount", "party_account_currency")}</strong></div>
					<ul>${own.map((row) => html`<li><a href="${path("invoices", row.name)}">${row.bill_no || row.name}</a><span>${payWhen(row.payment)}<small>${payNote(row.payment)}</small></span><b>${money(row.outstanding_amount, row.party_account_currency)}</b></li>`)}</ul></section>` : "";
			})}
			${review.length ? html`<section class="paygroup"><div class="top"><h2>Still being checked</h2><strong>${totals(review, "grand_total", "currency")}</strong></div>
				<ul>${review.map((row) => html`<li><a href="${path("invoices", row.name)}">${row.bill_no || row.name}</a><span>Sent ${date(row.creation)}<small>The date is set after approval</small></span><b>${money(row.grand_total, row.currency)}</b></li>`)}</ul></section>` : ""}
			${rows.length || review.length ? "" : empty("No payments coming up", "When the buyer approves an invoice, its expected payment date appears here.")}`;
	}

	// ---------- invoice ----------

	async function invoiceForm(name) {
		const data = await get("orders.get_order", { name });
		const rows = data.items.filter((row) => row.to_invoice > 0);
		const back = html`<a class="back" href="${path("orders", name)}">Back to ${name}</a>`;
		if (!rows.length || !data.can_invoice) return html`${back}<h1>Submit invoice</h1>${empty("Nothing to invoice right now", data.progress.service ? "Services can be invoiced after the buyer has approved the finished work, and only once." : "Goods can be invoiced after the buyer has received them, and only once.")}`;
		after(() => {
			const form = $("#invoice");
			const rates = Object.fromEntries(rows.map((row) => [row.name, row.rate]));
			const total = () => {
				$("#net").textContent = money(itemRows().reduce((sum, row) => sum + row.qty * rates[row.name], 0), data.currency);
			};
			form.addEventListener("input", total);
			total();
			bindPaper(form, (values, boxes) => {
				const net = boxes.reduce((sum, row) => sum + row.qty * rates[row.name], 0);
				return html`<div class="bill"><div class="from"><strong>${supplierName()}</strong><span>Invoice</span></div>
					<div class="big"><div><span>Number</span><strong>${values.bill_no || "Not filled in"}</strong></div><div><span>Date</span><strong>${date(values.bill_date)}</strong></div></div>
					${line("Bill to", data.company)}${line("Order", name)}
					<ul>${rows.map((row, i) => boxes[i].qty > 0 ? html`<li><span>${row.item_name}<small>${number(boxes[i].qty)} x ${money(row.rate, data.currency)}</small></span><strong>${money(boxes[i].qty * row.rate, data.currency)}</strong></li>` : "")}</ul>
					<div class="sumline"><span>Before tax</span><strong>${money(net, data.currency)}</strong></div>${values.invoice_total ? html`<div class="sumline"><span>Your total with tax</span><strong>${money(values.invoice_total, data.currency)}</strong></div>` : ""}</div>
					<p class="soft small">A preview only. The buyer receives the file you attach.</p>`;
			});
			onSubmit(form, async (values, _, file) => {
				const result = await post("billing.submit_invoice", { data: { ...values, order: name, items: itemRows() } }, file);
				await done(result.total_matches ? "Invoice submitted" : `Invoice submitted. The order comes to ${money(result.grand_total, result.currency)}, so the buyer will check the difference.`, path("invoices", result.name));
			});
		});
		return html`${back}<div class="head"><div><h1>Submit invoice for ${name}</h1><p class="lead">Rates come from the order. If your rate is different, message the buyer before you invoice.</p></div></div>
			${withPaper(html`<form id="invoice">${step(1, "What you are billing")}${quantityTable(rows, "to_invoice", "Can be invoiced")}
			<p style="margin:-12px 0 28px" ${express ? html`hidden` : ""}>Before tax: <strong id="net"></strong></p>
			<div class="fields">${step(2, "Your invoice")}${input("bill_no", "Invoice number", { required: true })}${input("bill_date", "Invoice date", { type: "date", required: true, value: boot.today, max: boot.today })}
			${input("invoice_total", `Invoice total with tax (${data.currency})`, { type: "number", min: "0", hint: "We compare it with the order and flag any difference" })}${upload("Invoice file", Boolean(can.invoice_attachment_required))}</div>
			<p class="error" role="alert"></p><button class="btn main">Submit invoice</button></form>`)}`;
	}

	async function invoicePage(name) {
		const [data, chat] = await Promise.all([
			get("billing.get_invoice", { name }),
			get("account.get_messages", { doctype: "Purchase Invoice", name }),
		]);
		after(() => bindMessages(chat));
		const review = data.state === "Under review";
		return html`<a class="back" href="${path("invoices")}">All invoices</a>
			<div class="head"><div><h1>Invoice ${data.bill_no || data.name}</h1><p class="lead">${data.company}, dated ${date(data.bill_date || data.posting_date)}. ${tag(data.state)}</p></div>
			${review ? "" : html`<a class="btn" href="${pdf("Purchase Invoice", name)}">Download PDF</a>`}</div>
			${data.state === "Debit note" ? "" : payStages(data)}
			<section><dl class="facts">${review ? "" : html`${fact("Payment due", date(data.due_date))}${fact("Unpaid", money(data.outstanding_amount, data.party_account_currency))}`}${fact("Buyer's reference", data.name)}
				${data.files.length ? html`<div><dt>Your file</dt><dd>${files(data.files)}</dd></div>` : ""}</dl></section>
			<section><h2>Items</h2><table class="stack"><thead><tr><th>Item</th><th>Order</th><th class="num">Quantity</th><th class="num">Rate</th><th class="num">Amount</th></tr></thead><tbody>
			${data.items.map((row) => html`<tr><td>${row.item_name}</td><td data-label="Order">${row.purchase_order ? html`<a href="${path("orders", row.purchase_order)}">${row.purchase_order}</a>` : ""}</td>
				<td data-label="Quantity" class="num">${number(row.qty)} ${row.uom}</td><td data-label="Rate" class="num">${money(row.rate, data.currency)}</td><td data-label="Amount" class="num">${money(row.amount, data.currency)}</td></tr>`)}</tbody>
			<tfoot>${data.taxes.map((tax) => html`<tr><td colspan="4">${tax.description}</td><td class="num">${money(tax.amount, data.currency)}</td></tr>`)}<tr><td colspan="4">Total</td><td class="num">${money(data.grand_total, data.currency)}</td></tr></tfoot></table></section>
			${data.payments.length ? html`<section><h2>Payments</h2><table class="stack"><thead><tr><th>Reference</th><th>Paid on</th><th class="num">Amount</th></tr></thead><tbody>${data.payments.map((row) => html`<tr><td>${row.reference_no || row.name}</td><td data-label="Paid on">${date(row.posting_date)}</td><td data-label="Amount" class="num">${money(row.allocated_amount, data.party_account_currency)}</td></tr>`)}</tbody></table></section>` : ""}
			${messages("Purchase Invoice", name, chat)}`;
	}

	// ---------- spreadsheets ----------

	function saveCsv(filename, rows) {
		const safe = (value) => {
			let text = String(value ?? "");
			// a leading = + - @ would run as a formula in Excel
			if (/^[=+\-@\t\r]/.test(text) && Number.isNaN(Number(text))) text = "'" + text;
			return `"${text.replace(/"/g, '""')}"`;
		};
		const blob = new Blob(["\ufeff" + rows.map((row) => row.map(safe).join(",")).join("\r\n")], { type: "text/csv" });
		const link = document.createElement("a");
		link.href = URL.createObjectURL(blob);
		link.download = filename;
		link.click();
		setTimeout(() => URL.revokeObjectURL(link.href), 1000);
	}

	function readCsv(text) {
		text = text.replace(/^\ufeff/, "");
		const head = text.split(/\r?\n/, 1)[0];
		const mark = [",", ";", "\t"].sort((a, b) => head.split(b).length - head.split(a).length)[0];
		const rows = [[""]];
		let quoted = false;
		for (let i = 0; i < text.length; i++) {
			const c = text[i];
			const row = rows[rows.length - 1];
			if (quoted) {
				if (c === '"' && text[i + 1] === '"') { row[row.length - 1] += '"'; i++; }
				else if (c === '"') quoted = false;
				else row[row.length - 1] += c;
			} else if (c === '"') quoted = true;
			else if (c === mark) row.push("");
			else if (c === "\n") rows.push([""]);
			else if (c !== "\r") row[row.length - 1] += c;
		}
		return rows.filter((row) => row.some((cell) => cell.trim()));
	}

	function bindQuoteSheet(name, lines, currency, changed) {
		$("#sheet-out").addEventListener("click", () => {
			const entered = Object.fromEntries(itemRows().map((row) => [row.name, row]));
			saveCsv(`${name}-quote.csv`.replace(/\//g, "-"), [
				["No.", "Item code", "Item", "Needed", "Unit", "You can supply", `Rate (${currency})`, "Lead time (days)"],
				...lines.map((row, i) => [i + 1, row.item_code, row.item_name, row.qty, row.uom, entered[row.name].qty, entered[row.name].rate, entered[row.name].lead_time_days]),
			]);
		});
		$("#sheet-in").addEventListener("click", () => $("#sheet-file").click());
		$("#sheet-file").addEventListener("change", async (event) => {
			const file = event.target.files[0];
			event.target.value = "";
			if (!file) return;
			const error = $("#quote .error");
			error.textContent = "";
			const boxes = $$("tr[data-item]");
			const updates = [];
			const problems = [];
			for (const [i, row] of readCsv(await file.text()).slice(1).entries()) {
				const at = Number(row[0]) - 1;
				// both the line number and the item code must match, so a re-sorted or different sheet cannot fill wrong prices
				if (row.length < 8 || !lines[at] || row[1].replace(/^'/, "").trim() !== lines[at].item_code) {
					problems.push(i + 2);
					continue;
				}
				const values = row.slice(5, 8).map((cell) => cell.replace(/[,\s\u20b9$]/g, ""));
				if (values.some((value) => value && !(Number(value) >= 0))) problems.push(i + 2);
				else updates.push([boxes[at], values]);
			}
			if (problems.length || !updates.length) {
				error.textContent = updates.length || problems.length
					? `Nothing was filled in. Check row ${problems.join(", ")} of the sheet: keep the first five columns as downloaded, use numbers only, and save as CSV.`
					: "The sheet has no rows. Download it again and save it as CSV after filling it in.";
				return;
			}
			for (const [box, values] of updates) {
				["qty", "rate", "lead_time_days"].forEach((key, k) => { $(`[data-field=${key}]`, box).value = values[k]; });
			}
			dirty = true;
			changed();
			toast(`${plural(updates.length, "item")} filled in. Check the prices, then send.`);
		});
	}

	async function packingSlip(name) {
		const data = await get("orders.get_packing_slip", { name });
		after(() => $("#print").addEventListener("click", () => window.print()));
		return html`<div class="noprint"><a class="back" href="${path("orders", data.purchase_order)}">Back to ${data.purchase_order}</a>
			<div class="bar"><p class="lead">Put one copy in the box and give one to the driver.</p><button class="btn main" id="print">Print packing slip</button></div></div>
			<div class="slip"><div class="head"><div><h1>Packing slip</h1><p class="sum">${data.name}</p></div><div class="num"><p>Dispatched ${date(data.dispatch_date)}</p><p>Expected ${date(data.expected_arrival)}</p></div></div>
			<section><dl class="facts"><div><dt>From</dt><dd><strong>${data.from_name}</strong><div class="pre">${data.from_address}</div></dd></div><div><dt>To</dt><dd><strong>${data.to_name}</strong><div class="pre">${data.to_address}</div></dd></div></dl></section>
			<section><dl class="facts">${fact("Order", data.purchase_order)}${fact("Delivery note no.", data.supplier_delivery_note)}${fact("Transporter", data.transporter)}${fact("Tracking / LR no.", data.tracking_no)}${fact("Vehicle no.", data.vehicle_no)}${fact("E-way bill no.", data.eway_bill_no)}${fact("Packages", data.packages)}</dl></section>
			<table><thead><tr><th>No.</th><th>Item code</th><th>Item</th><th class="num">Quantity</th><th class="num">Received</th></tr></thead><tbody>${data.items.map((row, i) => html`<tr><td>${i + 1}</td><td>${row.item_code}</td><td>${row.item_name}</td><td class="num">${number(row.qty)} ${row.uom}</td><td></td></tr>`)}</tbody></table>
			${data.remarks ? html`<p class="pre" style="margin-top:20px">${data.remarks}</p>` : ""}
			<div class="signs"><span>Packed by</span><span>Received by, with date</span></div></div>`;
	}

	// ---------- goods received ----------

	async function receiptPage(name) {
		const [data, chat] = await Promise.all([
			get("receipts.get_receipt", { name }),
			get("account.get_messages", { doctype: "Purchase Receipt", name }),
		]);
		after(() => bindMessages(chat));
		const returned = data.state === "Returned";
		return html`<a class="back" href="${path("receipts")}">All goods received</a>
			<div class="head"><div><h1>${data.name}</h1><p class="lead">${returned ? "Sent back to you" : "Received"} by ${data.company} on ${date(data.date)}. ${tag(data.state)}</p></div><a class="btn" href="${pdf("Purchase Receipt", name)}">Download PDF</a></div>
			${data.state === "Accepted in full" ? "" : html`<div class="note bad">${returned ? "These goods are on their way back to you." : "Some goods did not pass the buyer's check."} If you disagree or need photos, write to the buyer below.</div>`}
			${data.supplier_delivery_note || data.tracking_no || data.return_against ? html`<section><dl class="facts">${fact("Your delivery note", data.supplier_delivery_note)}${fact("Tracking / LR no.", data.tracking_no)}${data.return_against ? html`<div><dt>Returned from</dt><dd><a href="${path("receipts", data.return_against)}">${data.return_against}</a></dd></div>` : ""}</dl></section>` : ""}
			<section><h2>Items</h2><table class="stack"><thead><tr><th>Item</th><th>Order</th>${returned ? html`<th class="num">Returned</th>` : html`<th class="num">Accepted</th><th class="num">Rejected</th>`}</tr></thead><tbody>
			${data.items.map((row) => html`<tr><td><strong>${row.item_name}</strong>${codes(row)}${row.failed_checks.map((check) => html`<div class="small late">${check.check}: measured ${check.measured || "nothing"}, expected ${check.expected || "a pass"}</div>`)}</td>
				<td data-label="Order">${row.purchase_order ? html`<a href="${path("orders", row.purchase_order)}">${row.purchase_order}</a>` : ""}</td>
				${returned ? html`<td data-label="Returned" class="num">${number(Math.abs(row.accepted))} ${row.uom}</td>` : html`<td data-label="Accepted" class="num">${number(row.accepted)} ${row.uom}</td><td data-label="Rejected" class="num">${row.rejected ? html`<span class="late">${number(row.rejected)} ${row.uom}</span>` : "0"}</td>`}</tr>`)}</tbody></table></section>
			${messages("Purchase Receipt", name, chat)}`;
	}

	function performanceCharts({ months, orders, delivery, quality, quotes }) {
		const ring = (title, percent, text) => html`<section class="ring"><div class="dial" style="--p:${percent ?? 0}"><strong>${percent === null ? "None" : `${percent}%`}</strong></div><div><h2>${title}</h2><p class="soft small">${text}</p></div></section>`;
		const totals = Object.entries(orders).map(([code, row]) => [code, Object.values(row).reduce((a, b) => a + b, 0)]).sort((a, b) => b[1] - a[1]);
		const code = totals.length ? totals[0][0] : null;
		const top = code ? Math.max(...Object.values(orders[code]), 1) : 1;
		const short = (value) => new Intl.NumberFormat(locale(code), { notation: "compact", maximumFractionDigits: 1 }).format(value);
		return html`<div class="rings">${ring("On-time delivery", delivery.percent, `${plural(delivery.total, "item")} received`)}${ring("Accepted in full", quality.percent, "no rejection or return")}
			${ring("Quotes won", quotes.sent ? Math.round((100 * quotes.won) / quotes.sent) : null, `${quotes.won} of ${quotes.sent} became orders`)}</div>
			${code ? html`<section><h2>Order value before tax (${code})</h2><div class="columns" aria-hidden="true">${months.map((month) => {
				const value = orders[code][month] || 0;
				return html`<div title="${value ? money(value, code) : "No orders"}"><span>${value ? short(value) : ""}</span><i style="height:${(170 * value) / top}px"></i><em>${MONTHS[Number(month.slice(5)) - 1]}</em></div>`;
			})}</div></section>` : ""}`;
	}

	Object.assign(pages, {
		async receipts(name) {
			if (name) return receiptPage(name);
			const { view = "all" } = query();
			const first = await get("receipts.list_receipts", { view });
			const row = (receipt) => html`<tr class="row"><td><a href="${path("receipts", receipt.name)}">${receipt.name}</a><div class="soft">${receipt.supplier_delivery_note ? `Your note ${receipt.supplier_delivery_note}` : ""}</div></td>
				<td data-label="Date">${date(receipt.posting_date)}</td>
				<td>${receipt.items.slice(0, 4).map((item) => html`<div>${number(Math.abs(item.qty))} ${item.uom} ${item.item_name}${item.rejected_qty ? html` <span class="late">${number(item.rejected_qty)} rejected</span>` : ""}</div>`)}${receipt.items.length > 4 ? html`<div class="soft">and ${receipt.items.length - 4} more</div>` : ""}</td>
				<td data-label="Result">${tag(receipt.state)}</td></tr>`;
			after(() => more("receipts.list_receipts", { view }, first, row));
			return html`<div class="head"><div><h1>Goods received</h1><p class="lead">What the buyer's store accepted, rejected or sent back.</p></div></div>
				<div class="bar">${tabs(view, [["all", "All"], ["problems", "Rejected or returned"]], "receipts")}</div>
				${first.rows.length ? html`<table class="stack"><thead><tr><th>Receipt</th><th>Date</th><th>Goods</th><th>Result</th></tr></thead><tbody id="rows">${first.rows.map(row)}</tbody></table>${moreButton(first)}`
				: view === "problems" ? empty("No rejected or returned goods", "Everything delivered so far was accepted.") : empty("Nothing received yet", "Once the store receives your goods, the result appears here.")}`;
		},

		async messages(general) {
			if (general) {
				const chat = await get("account.get_messages", { doctype: "Supplier", name: supplier });
				after(() => bindMessages(chat));
				return html`<a class="back" href="${path("messages")}">All messages</a><div class="head"><div><h1>General questions</h1><p class="lead">For anything that is not about one order, request or invoice.</p></div></div>${messages("Supplier", supplier, chat)}`;
			}
			const rows = await get("account.list_threads");
			return html`<div class="head"><div><h1>Messages</h1><p class="lead">To write about an order, request, receipt or invoice, open it and use the box at the bottom.</p></div><a class="btn main" href="${path("messages", "general")}">Ask a general question</a></div>
				${rows.length ? html`<ul class="threads">${rows.map((row) => html`<li class="${row.unread ? "unread" : ""}"><a href="${threadLink(row)}"><span class="topic">${threadName(row)} ${row.unread ? html`<span class="count">${row.unread} new</span>` : ""}</span>
					${express ? html`<span class="face" aria-hidden="true">${(row.sender_name || "?").split(/\s+/).map((part) => part[0]).slice(0, 2).join("").toUpperCase()}</span>` : ""}<span class="text">${row.sent_by === "Supplier" ? "You: " : ""}${row.message}</span><span class="soft small">${row.sender_name}, ${date(row.creation)}</span></a></li>`)}</ul>` : empty("No messages yet", "Conversations with your buyer are collected here.")}`;
		},

		async items() {
			const data = await get("items.list_items");
			after(() => {
				for (const button of $$("[data-price]")) button.addEventListener("click", () => {
					const row = data.items[button.dataset.price];
					const unit = row.agreed_uom || row.last_uom || row.stock_uom;
					ask({
						title: `New price for ${row.item_name}`,
						text: "The buyer reviews it first. Orders you already have keep their price.",
						button: "Send price request",
						body: html`${input("rate", `New price per ${unit} (${data.price_currency})`, { type: "number", required: true, min: "0" })}${input("effective_from", "Effective from", { type: "date", required: true, min: boot.today, value: boot.today })}
							${textarea("reason", "Reason", { required: true, hint: "For example raw material cost" })}${upload("Price list or proof", false)}`,
						action: async (values, form, file) => {
							await post("items.request_price", { data: { ...values, item_code: row.item_code } }, file);
							await done("Price request sent");
						},
					});
				});
			});
			const ask_price = can.allow_price_requests && data.price_currency;
			return html`<div class="head"><div><h1>Items and prices</h1><p class="lead">What you supply, with the agreed price and the price on your last order.</p></div></div>
				${express && data.items.length ? html`<div class="cards">${data.items.map((row, i) => html`<article class="card"><div class="top"><span class="mono" aria-hidden="true">${row.item_name.slice(0, 2)}</span>${row.pending ? tag("Pending Review") : ""}</div>
					<h2>${row.item_name}</h2>${codes({ ...row, supplier_part_no: row.part_no })}<p class="price">${row.agreed_rate || row.last_rate ? money(row.agreed_rate || row.last_rate, row.agreed_rate ? row.agreed_currency : row.currency) : "No price yet"}</p>
					<p class="soft small">${row.agreed_rate ? `Agreed price per ${row.agreed_uom}` : row.last_rate ? `Last order, ${date(row.last_date)}` : ""}</p><p class="small">${number(row.year_qty)} ${row.stock_uom} ordered in 12 months</p>
					${!row.pending && ask_price ? html`<button class="btn" data-price="${i}" aria-label="Ask for a new price for ${row.item_name}">Ask for new price</button>` : ""}</article>`)}</div>` : data.items.length ? html`<section><table class="stack"><thead><tr><th>Item</th><th class="num">Agreed price</th><th class="num">Last order price</th><th class="num">Ordered in 12 months</th><th></th></tr></thead><tbody>
				${data.items.map((row, i) => html`<tr><td><strong>${row.item_name}</strong>${codes({ ...row, supplier_part_no: row.part_no })}</td>
					<td data-label="Agreed price" class="num">${row.agreed_rate ? html`<span>${money(row.agreed_rate, row.agreed_currency)}<span class="soft small"> per ${row.agreed_uom}</span></span>` : html`<span class="soft">None</span>`}</td>
					<td data-label="Last order price" class="num">${row.last_rate ? html`<div>${money(row.last_rate, row.currency)}<div class="soft">${date(row.last_date)}</div></div>` : ""}</td>
					<td data-label="Ordered in 12 months" class="num">${number(row.year_qty)} ${row.stock_uom}</td>
					<td>${row.pending ? tag("Pending Review") : ask_price ? html`<button class="link" data-price="${i}" aria-label="Ask for a new price for ${row.item_name}">Ask for new price</button>` : ""}</td></tr>`)}</tbody></table></section>` : empty("No items yet", "Items appear here after your first order.")}
				${data.requests.length ? html`<section><h2>Your price requests</h2><table class="stack"><thead><tr><th>Item</th><th class="num">Current</th><th class="num">Requested</th><th>Effective from</th><th>Status</th></tr></thead><tbody>
				${data.requests.map((row) => html`<tr><td>${row.item_name}<div class="soft">per ${row.uom}</div></td><td data-label="Current" class="num">${row.current_rate ? money(row.current_rate, row.currency) : ""}</td><td data-label="Requested" class="num">${money(row.proposed_rate, row.currency)}</td><td data-label="Effective from">${date(row.effective_from)}</td>
					<td data-label="Status"><div>${tag(row.status)}${row.reviewer_note ? html`<div class="soft">${row.reviewer_note}</div>` : ""}</div></td></tr>`)}</tbody></table></section>` : ""}`;
		},

		async calendar() {
			const month = /^20\d\d-(0[1-9]|1[0-2])$/.test(query().month) ? query().month : boot.today.slice(0, 7);
			const data = await get("insights.get_calendar", { month });
			const [y, m] = month.split("-").map(Number);
			const move = (by) => { const d = new Date(Date.UTC(y, m - 1 + by, 1)); return `${path("calendar")}?month=${d.toISOString().slice(0, 7)}`; };
			const length = new Date(Date.UTC(y, m, 0)).getUTCDate();
			const lead = (new Date(Date.UTC(y, m - 1, 1)).getUTCDay() + 6) % 7; // weeks start on Monday
			const labels = { delivery: "Deliver", arrival: "Arrives", payment: "Payment due" };
			const event = (row) => html`<a class="event ${row.kind}" href="#/${row.target.split("/").map(encodeURIComponent).join("/")}" title="${row.detail || ""}"><b>${labels[row.kind]}</b> ${row.title}${row.amount ? html`<span>${money(row.amount, row.currency)}</span>` : ""}</a>`;
			const byDay = {};
			for (const row of data.events) (byDay[Number(String(row.date).slice(8, 10))] ||= []).push(row);
			const days = Array.from({ length }, (_, i) => i + 1);
			return html`<div class="head"><h1>${MONTHS[m - 1]} ${y}</h1><div class="actions row"><a class="btn" href="${move(-1)}">Previous</a><a class="btn" href="${path("calendar")}">This month</a><a class="btn" href="${move(1)}">Next</a></div></div>
				${data.events.length ? "" : html`<p class="lead" style="margin-bottom:20px">Nothing is scheduled this month.</p>`}
				<div class="month"><div class="week">${"Mon Tue Wed Thu Fri Sat Sun".split(" ").map((name) => html`<span>${name}</span>`)}</div><div class="days">
				${Array.from({ length: lead }, () => html`<div class="day blank"></div>`)}
				${days.map((day) => { const iso = `${month}-${String(day).padStart(2, "0")}`; return html`<div class="day ${byDay[day] ? "" : "free"} ${iso === boot.today ? "today" : ""}"><span class="date">${day}<span class="long"> ${MONTHS[m - 1]}</span></span>${(byDay[day] || []).map(event)}</div>`; })}</div></div>`;
		},

		async performance() {
			const data = await get("insights.get_performance");
			const label = (month) => { const [y, m] = month.split("-"); return `${MONTHS[m - 1]} ${y}`; };
			const share = (row) => (row ? Math.round((100 * row.good) / row.total) : null);
			const currencies = Object.keys(data.orders);
			const rate = (row) => row ? html`<span class="meter" aria-hidden="true"><i style="width:${share(row)}%"></i></span><span>${share(row)}%</span>` : html`<span class="soft">None</span>`;
			const figure = (title, value, text) => html`<div><h2>${title}</h2><p class="sum">${value}</p><p class="soft small">${text}</p></div>`;
			const { delivery, quality, quotes } = data;
			return html`<div class="head"><div><h1>Performance</h1><p class="lead">Your last 12 months, worked out from the buyer's own records.</p></div></div>
				${express ? performanceCharts(data, label, share) : ""}
				<section class="figures" ${express ? html`hidden` : ""}>${figure("On-time delivery", delivery.percent === null ? "No data" : `${delivery.percent}%`, `${plural(delivery.total, "item")} received`)}
				${figure("Accepted in full", quality.percent === null ? "No data" : `${quality.percent}%`, "no rejection or return")}
				${figure("Quotes that became orders", quotes.sent ? `${quotes.won} of ${quotes.sent}` : "No data", "quotations the buyer evaluated")}</section>
				<section><h2>Month by month</h2><table class="stack"><thead><tr><th>Month</th>${currencies.map((c) => html`<th>Orders before tax (${c})</th>`)}<th>On time</th><th>Accepted in full</th></tr></thead><tbody>
				${[...data.months].reverse().map((month) => html`<tr><td>${label(month)}</td>${currencies.map((c) => { const value = data.orders[c][month] || 0; const top = Math.max(...Object.values(data.orders[c]), 1);
					return html`<td data-label="Orders (${c})"><div class="barcell"><span class="meter" aria-hidden="true"><i style="width:${Math.max((100 * value) / top, 0)}%"></i></span><span>${value ? money(value, c) : html`<span class="soft">None</span>`}</span></div></td>`; })}
					<td data-label="On time"><div class="barcell short">${rate(delivery.months[month])}</div></td><td data-label="Accepted in full"><div class="barcell short">${rate(quality.months[month])}</div></td></tr>`)}</tbody></table></section>
				${delivery.late.length ? html`<section><h2>Recent late deliveries</h2><ul class="plain">${delivery.late.map((row) => html`<li><a href="${path("receipts", row.receipt)}">${row.receipt}</a> ${row.item_name}, ${plural(row.days, "day")} late on ${date(row.date)}</li>`)}</ul></section>` : ""}
				${quality.rejected.length ? html`<section><h2>Recent rejections and returns</h2><ul class="plain">${quality.rejected.map((row) => html`<li><a href="${path("receipts", row.receipt)}">${row.receipt}</a> ${number(row.qty)} ${row.uom} ${row.item_name}, ${date(row.date)}</li>`)}</ul></section>` : ""}`;
		},
	});

	// ---------- statement ----------

	const paymentTabs = (view) => tabs(view, [["upcoming", "Coming up"], ["list", "Payments received"], ["statement", "Account statement"]], "payments");

	async function statementPage() {
		const { from = "", to = "", account = "" } = query();
		const [company, currency] = account.split("|");
		const data = await get("billing.get_statement", { from_date: from, to_date: to, company, currency });
		const current = `${data.company}|${data.currency}`;
		const kind = { "Purchase Invoice": "Invoice", "Payment Entry": "Payment", "Journal Entry": "Adjustment" };
		after(() => {
			$("#period").addEventListener("submit", (event) => {
				event.preventDefault();
				location.hash = `${path("payments")}?${new URLSearchParams({ view: "statement", ...Object.fromEntries(new FormData(event.target)) })}`;
			});
			const button = $("#csv");
			if (button) button.addEventListener("click", () => {
				saveCsv(`statement-${data.from_date}-to-${data.to_date}.csv`, [["Date", "Type", "Reference", "Document", "Billed", "Paid", "Balance"],
					[data.from_date, "Opening balance", "", "", "", "", data.opening],
					...data.rows.map((row) => [row.posting_date, kind[row.voucher_type] || row.voucher_type, row.reference, row.voucher_no,
						row.amount > 0 ? row.amount : "", row.amount < 0 ? -row.amount : "", row.balance])]);
			});
		});
		return html`<div class="head"><h1>Payments</h1>${data.accounts.length ? html`<button class="btn" id="csv">Download for Excel</button>` : ""}</div><div class="bar">${paymentTabs("statement")}</div>
			${data.accounts.length ? html`<form id="period"><div class="fields" style="align-items:end">
				${data.accounts.length > 1 ? field("account", "Account", html`<select id="f-account" name="account">${data.accounts.map((row) => html`<option value="${row.company}|${row.currency}" ${`${row.company}|${row.currency}` === current ? html`selected` : ""}>${row.company} (${row.currency})</option>`)}</select>`) : ""}
				${input("from", "From", { type: "date", value: data.from_date, required: true })}${input("to", "To", { type: "date", value: data.to_date, required: true })}<div><button class="btn">Show statement</button></div></div></form>
			<table class="stack"><thead><tr><th>Date</th><th>Entry</th><th class="num">Billed</th><th class="num">Paid</th><th class="num">Owed to you</th></tr></thead><tbody>
			<tr><td>${date(data.from_date)}</td><td>Opening balance</td><td></td><td></td><td data-label="Owed to you" class="num">${money(data.opening, data.currency)}</td></tr>
			${data.rows.map((row) => html`<tr><td>${date(row.posting_date)}</td><td>${kind[row.voucher_type] || row.voucher_type} ${row.reference}<div class="soft">${row.voucher_no}</div></td>
				<td data-label="Billed" class="num">${row.amount > 0 ? money(row.amount, data.currency) : ""}</td><td data-label="Paid" class="num">${row.amount < 0 ? money(-row.amount, data.currency) : ""}</td><td data-label="Owed to you" class="num">${money(row.balance, data.currency)}</td></tr>`)}</tbody>
			<tfoot><tr><td colspan="4">Balance on ${date(data.to_date)}</td><td class="num">${money(data.closing, data.currency)}</td></tr></tfoot></table>` : empty("No account activity yet", "Your statement starts with your first approved invoice.")}`;
	}

	// ---------- paging ----------

	const moreButton = (page) => (page.more ? html`<p style="margin-top:20px"><button class="btn" id="more">Show more</button></p>` : "");
	function more(method, args, first, row) {
		const button = $("#more");
		if (!button) return;
		let start = first.rows.length;
		button.addEventListener("click", async () => {
			button.disabled = true;
			try {
				const page = await get(method, { ...args, start });
				$("#rows").insertAdjacentHTML("beforeend", page.rows.map(row).join(""));
				start += page.rows.length;
				button.hidden = !page.more;
			} catch (problem) {
				toast(problem.message);
			}
			button.disabled = false;
		});
	}

	// ---------- frame and routing ----------

	const NAV = [
		["home", "Home"],
		["rfqs", "Quote requests"],
		["orders", "Orders"],
		["shipments", "Shipments"],
		["receipts", "Goods received"],
		["invoices", "Invoices"],
		...(can.allow_statement ? [["payments", "Payments"]] : []),
		["calendar", "Calendar", true],
		["messages", "Messages"],
		["items", "Items and prices"],
		["performance", "Performance"],
		["documents", "Documents", true],
		["company", "Company details"],
	];

	let afterRender = [];
	const after = (callback) => afterRender.push(callback);

	const route = () => {
		const [hash] = location.hash.replace(/^#\/?/, "").split("?");
		const [page, ...rest] = hash.split("/").map((part) => {
			try { return decodeURIComponent(part); } catch { return part; }
		});
		return { page: Object.hasOwn(pages, page) && NAV.some(([key]) => key === page) ? page : "home", rest };
	};
	const query = () => Object.fromEntries(new URLSearchParams(location.hash.split("?")[1] || ""));

	function setCounts({ tasks, unread }) {
		waiting = tasks;
		counts = { messages: unread };
		const place = { quote: "rfqs", confirm: "orders", ship: "orders", service: "orders", invoice: "orders", document: "documents" };
		for (const task of tasks) counts[place[task.kind]] = (counts[place[task.kind]] || 0) + 1;
		counts.home = tasks.length;
		drawNav();
	}
	const refreshCounts = () => fetchNow("home.get_home").then((data) => setCounts(data)).catch(() => {});

	function drawNav() {
		const { page } = route();
		$("nav").innerHTML = NAV.map(([key, label, gap]) => html`<a href="${path(key)}" ${express ? html`title="${label}"` : ""} ${gap ? html`class="gap"` : ""} ${key === page ? html`aria-current="page"` : ""}>${icon(key)}<span class="label">${label}</span>
			${key !== "home" && counts[key] ? html`<span class="count" aria-label="${counts[key]} ${key === "messages" ? "unread" : "waiting"}">${counts[key]}</span>` : ""}</a>`).join("");
		for (const link of $$(".dock [data-key]")) {
			const { key } = link.dataset;
			if (key === page) link.setAttribute("aria-current", "page");
			else link.removeAttribute("aria-current");
			$("i", link).textContent = (key !== "home" && counts[key]) || "";
		}
	}

	const drawn = (paths) => new Markup(`<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${paths}</svg>`);
	const LINES = {
		key: drawn('<rect x="4" y="11" width="16" height="10" rx="2.5"/><path d="M8 11V7.5a4 4 0 0 1 8 0V11"/>'),
		out: drawn('<path d="M9 21H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3M16 17l5-5-5-5M21 12H9"/>'),
		side: drawn('<path d="m14 7-5 5 5 5"/>'),
		down: drawn('<path d="m7 10 5 5 5-5"/>'),
	};
	/** Fusion: the profile picture opens a menu with the supplier, the password and signing out. */
	const accountMenu = (name, initials) => html`<div class="me"><button id="me" type="button" aria-expanded="false" aria-controls="account"><span class="face" aria-hidden="true">${initials}</span>
			<span class="names"><strong data-supplier-name>${name}</strong><span class="soft small">${boot.user}</span></span>${LINES.down}</button>
		<div id="account" hidden><div class="top"><span class="face" aria-hidden="true">${initials}</span><div><strong>${boot.user}</strong><span class="soft small" data-supplier-name>${name}</span></div></div>
			${boot.suppliers.length > 1 ? html`<label for="switch">Supplier</label><select id="switch">${supplierOptions()}</select>` : ""}
			${boot.whatsapp ? html`<a href="${path("company")}">${icon("messages")}WhatsApp alerts</a>` : ""}<a href="/update-password">${LINES.key}Change password</a><a href="/login" data-sign-out>${LINES.out}Sign out</a></div></div>`;
	function bindAccount() {
		const button = $("#me");
		const menu = $("#account");
		const show = (open) => { menu.hidden = !open; button.setAttribute("aria-expanded", open); };
		button.addEventListener("click", () => show(menu.hidden));
		if ($("#switch")) $("#switch").addEventListener("change", () => show(false));
		document.addEventListener("click", (event) => { if (!event.target.closest(".me") || event.target.closest("#account a")) show(false); });
		document.addEventListener("keydown", (event) => {
			if (event.key !== "Escape" || menu.hidden) return;
			show(false);
			button.focus();
		});
	}
	/** Fusion: the side menu folds down to icons, and stays that way on the next visit. */
	function bindFold() {
		const root = document.documentElement;
		const button = $("#fold");
		const show = (folded) => {
			root.dataset.side = folded ? "folded" : "open";
			button.setAttribute("aria-expanded", !folded);
			button.setAttribute("aria-label", folded ? "Open the side menu" : "Fold the side menu");
			button.title = button.getAttribute("aria-label");
		};
		let folded = false;
		try { folded = localStorage.getItem("supplier-portal-side") === "folded"; } catch { /* storage blocked */ }
		show(folded);
		button.addEventListener("click", () => {
			folded = !folded;
			show(folded);
			try { localStorage.setItem("supplier-portal-side", folded ? "folded" : "open"); } catch { /* storage blocked */ }
		});
	}

	/** Modern design: side menu, a bar with search and account, and tabs at the bottom on phones. */
	function modernFrame(name) {
		const initials = boot.user.split(/\s+/).map((part) => part[0]).slice(0, 2).join("").toUpperCase();
		return html`<div class="frame">
			<div class="rail" id="rail"><a class="brand" href="${path("home")}">${boot.logo ? html`<img src="${boot.logo}" alt="${boot.title}">` : boot.title}</a>
				<nav aria-label="Main"></nav>
				${fusion ? html`<button id="fold" type="button" aria-controls="rail">${LINES.side}</button>`
					: html`<div class="who"><a href="/update-password">Change password</a><a href="/login" data-sign-out>Sign out</a></div>`}</div>
			<div class="page"><header class="tools">
				${fusion
					? html`<form id="jump" role="search">${icon("search")}<input name="search" type="search" autocomplete="off" role="combobox" aria-expanded="false" aria-controls="found" aria-autocomplete="list" placeholder="What do you want to do?" aria-label="What do you want to do? Type a job, an item or an order number"><kbd aria-hidden="true">/</kbd><ul id="found" role="listbox" aria-label="Matches" hidden></ul></form>`
					: html`<form id="jump" role="search">${icon("search")}<input name="search" type="search" placeholder="Find an order number" aria-label="Find an order number"></form>`}
				<button class="round" id="mode" type="button"></button>
				${fusion ? accountMenu(name, initials) : html`<div class="me"><span class="face" aria-hidden="true">${initials}</span><div>${boot.suppliers.length > 1
					? html`<select id="switch" aria-label="Supplier">${supplierOptions()}</select>` : html`<strong>${name}</strong>`}<span class="soft small">${boot.user}</span></div></div>`}</header>
				<main tabindex="-1"></main></div>
			<div class="dock">${[["home", "Home"], ["orders", "Orders"], ["invoices", "Invoices"], ["messages", "Messages"]].map(
				([key, label]) => html`<a href="${path(key)}" data-key="${key}">${icon(key)}<span>${label}</span><i></i></a>`)}
				<button id="menu" type="button" aria-expanded="false" aria-controls="rail">${icon("more")}<span>More</span></button></div>
			</div><div id="toast" role="status"></div>`;
	}
	const supplierOptions = () => boot.suppliers.map((row) => html`<option value="${row.name}" ${row.name === supplier ? html`selected` : ""}>${row.supplier_name}</option>`);

	function bindModernFrame() {
		const root = document.documentElement;
		const button = $("#mode");
		const show = () => {
			const dark = root.dataset.mode === "dark";
			button.innerHTML = String(icon(dark ? "light" : "dark"));
			button.setAttribute("aria-label", dark ? "Use light colours" : "Use dark colours");
			button.title = button.getAttribute("aria-label");
		};
		show();
		button.addEventListener("click", () => {
			root.dataset.mode = root.dataset.mode === "dark" ? "light" : "dark";
			try { localStorage.setItem("supplier-portal-mode", root.dataset.mode); } catch { /* storage blocked */ }
			show();
		});
		if (fusion) {
			const narrow = matchMedia("(max-width: 760px)");
			const hint = () => { $("#jump input").placeholder = narrow.matches ? "Search" : "What do you want to do?"; };
			narrow.addEventListener("change", hint);
			hint();
			bindFold();
			bindAccount();
			return bindCommand();
		}
		$("#jump").addEventListener("submit", (event) => {
			event.preventDefault();
			const text = new FormData(event.target).get("search").trim();
			if (text) location.hash = `${path("orders")}?view=all&search=${encodeURIComponent(text)}`;
			event.target.reset();
		});
	}

	function drawFrame() {
		const name = boot.suppliers.find((row) => row.name === supplier).supplier_name;
		app.innerHTML = modern ? modernFrame(name) : html`<div class="frame">
			<div class="topbar"><span>${boot.title}</span><button id="menu" aria-expanded="false" aria-controls="rail">Menu</button></div>
			<div class="rail" id="rail"><div class="brand">${boot.title}</div><nav aria-label="Main"></nav>
				<div class="who">${boot.suppliers.length > 1
					? html`<select id="switch" aria-label="Supplier">${supplierOptions()}</select>`
					: html`<strong>${name}</strong>`}${boot.user}<br><a href="/update-password">Change password</a><br><a href="/login" data-sign-out>Sign out</a></div></div>
			<main tabindex="-1"></main></div><div id="toast" role="status"></div>`;
		if (modern) bindModernFrame();
		$("#menu").addEventListener("click", () => toggleMenu());
		const select = $("#switch");
		if (select) select.addEventListener("change", () => {
			supplier = select.value;
			showSupplier();
			try { localStorage.setItem("supplier-portal", supplier); } catch { /* storage blocked */ }
			counts = {};
			if (route().page === "home") render();
			else location.hash = path("home");
		});
	}
	const showSupplier = () => {
		for (const place of $$("[data-supplier-name]")) place.textContent = boot.suppliers.find((row) => row.name === supplier).supplier_name;
	};
	const toggleMenu = (open = !$("#rail").classList.contains("open")) => {
		$("#rail").classList.toggle("open", open);
		$("#menu").setAttribute("aria-expanded", open);
	};

	async function render() {
		const id = ++renderId;
		const { page, rest } = route();
		const main = $("main");
		drawNav();
		main.setAttribute("aria-busy", "true");
		afterRender = [];
		let content;
		try {
			content = await pages[page](...rest);
		} catch (problem) {
			content = html`<div class="note bad"><p><strong>This page could not be loaded.</strong></p><p>${problem.message}</p></div><button class="btn" id="retry">Try again</button>`;
			afterRender = [() => $("#retry").addEventListener("click", render)];
		}
		if (id !== renderId) return; // the user has already moved on
		main.innerHTML = content;
		main.removeAttribute("aria-busy");
		document.title = `${$("h1", main) ? $("h1", main).textContent : "Error"} | ${boot.title}`;
		afterRender.forEach((callback) => callback());
	}

	// ERPNext 16 signs out only through a POST request, so a plain link is not enough
	document.addEventListener("click", async (event) => {
		const link = event.target.closest("[data-sign-out]");
		if (!link) return;
		event.preventDefault();
		try {
			const response = await fetch("/api/method/logout", { method: "POST", headers: { Accept: "application/json", "X-Frappe-CSRF-Token": boot.csrf_token } });
			if (!response.ok) throw new Error();
			location.href = "/login";
		} catch {
			link.textContent = "Could not sign out. Try again";
		}
	});

	if (!boot.suppliers.length) {
		app.innerHTML = html`<main><h1>Your login is not linked to a supplier</h1><p class="lead">You are signed in as ${boot.user}. Ask your buyer to add you under Portal Users on your supplier record, then reload this page.</p>
			<p style="margin-top:20px"><a class="btn" href="/login" data-sign-out>Sign out</a></p></main>`;
		return;
	}

	/** Links in emails name the supplier they are about. */
	function adoptSupplier() {
		const wanted = query().supplier;
		if (!wanted || wanted === supplier || !boot.suppliers.some((row) => row.name === wanted)) return;
		supplier = wanted;
		try { localStorage.setItem("supplier-portal", supplier); } catch { /* storage blocked */ }
		if ($("#switch")) $("#switch").value = supplier;
		showSupplier();
		counts = {};
	}

	adoptSupplier();
	drawFrame();
	render();
	if (route().page !== "home") refreshCounts();

	window.addEventListener("hashchange", () => {
		dirty = false;
		for (const dialog of $$("dialog")) dialog.close();
		toggleMenu(false);
		adoptSupplier();
		render().then(() => {
			window.scrollTo(0, 0);
			$("main").focus({ preventScroll: true });
		});
	});
	app.addEventListener("input", (event) => {
		if (event.target.closest("form") && !event.target.closest("[role=search], #period")) dirty = true;
	});
	// Express design: plus and minus buttons, and the name of a chosen file
	app.addEventListener("click", (event) => {
		const button = event.target.closest("[data-step]");
		if (!button) return;
		const box = $("input", button.parentElement);
		const value = Number(box.value || 0) + Number(button.dataset.step);
		box.value = Math.min(Math.max(value, 0), box.max ? Number(box.max) : Infinity);
		box.dispatchEvent(new Event("input", { bubbles: true }));
	});
	app.addEventListener("change", (event) => {
		const drop = event.target.closest(".drop");
		if (!drop) return;
		const chosen = [...event.target.files];
		drop.classList.toggle("has", Boolean(chosen.length));
		$("strong", drop).textContent = chosen.length ? chosen.map((file) => file.name).join(", ") : event.target.multiple ? "Drop files here or choose them" : "Drop a file here or choose one";
	});
	// downloads: show progress and a readable message, instead of opening an error page
	app.addEventListener("click", async (event) => {
		const link = event.target.closest('a[href*="account.download_"]');
		if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
		event.preventDefault();
		if (link.getAttribute("aria-busy")) return;
		link.setAttribute("aria-busy", "true");
		const label = link.textContent;
		if (link.classList.contains("btn")) link.textContent = "Preparing PDF…";
		try {
			const response = await fetch(link.href, { headers: { Accept: "application/json" } });
			if (!response.ok) await read(response);
			const isPdf = link.href.includes("account.download_pdf");
			const name = isPdf ? `${new URL(link.href).searchParams.get("name").replace(/\//g, "-")}.pdf` : label;
			const file = document.createElement("a");
			file.href = URL.createObjectURL(await response.blob());
			file.download = name;
			file.click();
			setTimeout(() => URL.revokeObjectURL(file.href), 60000);
			toast(`${name} downloaded`);
		} catch (problem) {
			toast(problem instanceof TypeError ? "No connection to the server. Check your internet and try again." : problem.message);
		}
		link.textContent = label;
		link.removeAttribute("aria-busy");
	});
	// a whole table row opens its first link
	app.addEventListener("click", (event) => {
		const row = event.target.closest("tr.row");
		if (row && !event.target.closest("a, button, input") && !String(getSelection())) $("a", row).click();
	});
	window.addEventListener("beforeunload", (event) => {
		if (dirty) event.preventDefault();
	});
})();
