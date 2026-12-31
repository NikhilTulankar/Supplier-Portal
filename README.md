# Supplier Portal for ERPNext

A self-service website for suppliers at `/supplier-portal`, with approval screens for your purchase team.
Tested on ERPNext v15 (15.129) and v16.

## Install

On the server, as the bench user:

```bash
mkdir -p ~/src && unzip /path/to/supplier_portal.zip -d ~/src
cd ~/src/supplier_portal
git init -b main && git add -A && git commit -m "Supplier Portal 1.0.0"

cd ~/frappe-bench
bench get-app ~/src/supplier_portal
bench --site your-site install-app supplier_portal
bench --site your-site clear-cache
bench restart        # production; on a development bench restart `bench start`
```

Try it on a copy of your site first, and take a backup before installing on the live one.

On Frappe Cloud, push the folder to a GitHub repository and add it to your bench as a custom app.

### Upgrade from an earlier version

```bash
unzip -o /path/to/supplier_portal.zip -d ~/src
cd ~/src/supplier_portal && git add -A && git commit -m "Supplier Portal update"
cd ~/frappe-bench/apps/supplier_portal && git pull ~/src/supplier_portal main
cd ~/frappe-bench && bench --site your-site migrate && bench --site your-site clear-cache && bench restart
```

Your data stays. New features, email alerts and the Fusion design are switched on; review them in **Supplier Portal Settings**.

## Set up

1. Open **Supplier Portal Settings**. Choose a **Default Buyer**, the portal title, and what suppliers may do.
2. Make sure a default outgoing **Email Account** exists. Invitations and replies go out by email.
3. Open a **Supplier**, click **Invite to Supplier Portal**, and enter the person's name and email.
   They get a link to set a password. After signing in they land on the portal.

People already listed under a supplier's Portal Users can use the portal straight away.
One login can belong to several suppliers; a switcher then appears in the menu.


## What suppliers can do, and what you see

| Supplier | Purchase team in ERPNext |
| --- | --- |
| Quotes on an RFQ, edits the quote, or declines with a reason | Draft **Supplier Quotation**. It locks for the supplier when you submit it. Declines show on the RFQ's supplier row |
| Confirms an order | **Supplier Response** and the standard Order Confirmation fields on the Purchase Order |
| Asks for new delivery dates | **Supplier Order Response** to approve or decline. Approving updates the order's dates |
| Sends a shipment notice | **Supplier Shipment Notice** with a button that creates the Purchase Receipt |
| Reports finished work on a service order, with photos or a signed report | **Supplier Service Report** to approve or send back. Services can be invoiced only after approval; switch this off in the settings |
| Submits an invoice with a file | Draft **Purchase Invoice** at the order's rates, linked to receipts. A different total is noted in the comments |
| Sees when each invoice will be paid: received, checked, payment date, paid | **Plan Payment** on a Purchase Invoice, or for several from the list. Without it the due date is shown |
| Follows invoices, payments and the account statement | Nothing to do |
| Uploads certificates with expiry dates | **Supplier Portal Document** to approve. Approving adds the file to the Supplier's attachments. Suppliers are reminded before expiry |
| Asks to change address or bank details | **Supplier Detail Request** to approve |
| Asks for a new item price from a date, with a reason | **Supplier Price Request**. Approving adds an Item Price for that supplier and ends the previous one |
| Sees goods accepted, rejected or returned, with the failed inspection values | Nothing to do. It comes from Purchase Receipts and Quality Inspections |
| Fills a long quote in Excel and loads it back as CSV | Nothing to do |
| Prints a packing slip for a shipment | Nothing to do |
| Sees a calendar of deliveries, arrivals and payments due | Nothing to do |
| Sees on-time delivery, quality, quotes won and order value for 12 months | Nothing to do |
| Sends messages on any RFQ, order, receipt or invoice, or a general question | **Messages** button on those forms and on the Supplier |

Everything waiting for you is on the **Supplier Portal** workspace.

Suppliers also get an email for a new order or quote request, rejected goods, an approved invoice, a planned payment date and a payment.
Each alert has its own switch in the settings. The same alerts can go out on WhatsApp.

## WhatsApp alerts

You need your own WhatsApp Business account with Meta. Meta charges for these messages.

1. In WhatsApp Manager, create a **Utility** template with the body shown in **Supplier WhatsApp Settings**, and wait for approval.
2. Enter the Phone Number ID, a permanent access token and the template name in **Supplier WhatsApp Settings**. Use **Send Test Message**.
3. Each supplier login turns alerts on under **Company details** with its own number. Nobody gets a message without doing this.

Every message is listed in **Supplier WhatsApp Message** with the reason if it failed. "Sent" means WhatsApp accepted it; delivery is shown in
WhatsApp Manager. The list is cleared after 90 days.

## Designs

Choose the look under **Supplier Portal Settings > Design**. Your brand colour is used in every design except Classic.

- **Fusion** (default): the most urgent job first, every order as a truck on its own lane, and one box that finds jobs,
  pages and orders. The side menu folds down to icons. Light and dark.
- **Express**, **Modern** and **Classic**: the earlier designs.

Upgrading to 1.4 switches the portal to Fusion once. You can change it back in the settings.

## Good to know

- Approving a price request needs permission to create Item Prices (the Purchase Master Manager role).
- Suppliers see values measured in a failed Quality Inspection. Remarks on the inspection stay internal.
- Nothing a supplier does posts to your ledger or stock. Your team submits every quotation, receipt and invoice.
- Approving a detail request does not change the supplier or bank account. Check bank changes by phone, on a number
  you already have, and then update the record yourself.
- Quantities on a service order that were already invoiced or received count as finished, so older orders are not asked for again.
- A payment on hold is shown as "On hold" to the supplier. The hold reason stays internal.
- By default, stock items can be invoiced only after receipt. Change this in the settings.
- Orders dated before the install day are not flagged for confirmation. Change **Ask for confirmation on orders dated from**.
- RFQ attachments are visible to suppliers only when **Send Attached Files** is ticked on the RFQ.
- Taxes on a draft invoice are copied from the order. Check fixed-amount charges when an order is invoiced in parts.
- ERPNext's older supplier pages (`/purchase-orders` and so on) still exist. Hide them in **Portal Settings** if you like.
- Uninstalling the app deletes its own records, such as shipment notices, messages and documents. Quotations, receipts and invoices stay.

## For developers

- `api/` holds the supplier endpoints. Each one starts with `current_supplier()` and loads records through
  `get_own_doc()` in `utils.py`. Portal users have no direct permission on this app's doctypes.
- `buyer.py` holds the desk actions, `quantities.py` works out what can still be shipped or invoiced.
- The portal page is plain JavaScript and CSS in `public/`, with no build step. `portal.css` holds the base and the Classic design;
  `portal-modern.css` restyles it. Colours are variables at the top of each file.
- Tests (on a test site only):

```bash
bench --site test-site set-config allow_tests true
bench --site test-site run-tests --module supplier_portal.tests.test_portal
bench --site test-site run-tests --module supplier_portal.tests.test_services
bench --site test-site run-tests --module supplier_portal.tests.test_payments
bench --site test-site run-tests --module supplier_portal.tests.test_whatsapp
```
