# AliExpress Product Import

Odoo 17 Community addon for Orange Technology Group / Mini Digital. It turns an AliExpress listing into an Odoo product. It does not place orders, read buyer details, or talk to the live Odoo server at `erp.minidigital.com.au`.

Install it by copying `odoo-addons/mdg_aliexpress_import` onto the Odoo addons path and updating the app list. The module name is `mdg_aliexpress_import`.

## API

The call is the AliExpress **Dropshipping** API method `aliexpress.ds.product.get` on the Open Platform IOP gateway.

| | |
| --- | --- |
| Docs | [openservice.aliexpress.com](https://openservice.aliexpress.com) (signature docs 1366 and 1367, Dropshipping category `aliexpress.ds.product.get`) |
| Product URL | `POST https://api-sg.aliexpress.com/sync` |
| Token URL | `POST https://api-sg.aliexpress.com/rest/auth/token/create` and `/auth/token/refresh` |
| Authorize URL | `https://api-sg.aliexpress.com/oauth/authorize` |
| Defaults | `ship_to_country=AU`, `target_currency=AUD`, `target_language=EN` |

This is the call that returns a public listing's title, description, gallery, package weight and size, and a price per SKU in the currency and ship-to country you ask for. The affiliate product API is a marketing feed and is thinner on package data. Seller product APIs describe the caller's own shop, not an arbitrary listing URL.

Signing is HMAC-SHA256 (`sign_method=sha256`), as in the current IOP docs. Parameters except `sign` are sorted by name, concatenated as name + value, and empty values are skipped. System calls such as `/auth/token/create` put the API path in front of that string. Business calls such as `aliexpress.ds.product.get` put the method name in the parameter list and do not prefix it. The App Secret is the HMAC key and is not sent. The module checks itself against the two published `helloworld` signatures from the HTTP sample.

The server clock needs to be within two hours of UTC. AliExpress rejects a stale timestamp.

## What gets stored

| AliExpress | Odoo |
| --- | --- |
| `subject` | Product name |
| Description HTML, tags removed | Internal description and sales description |
| First gallery image | Main image |
| Further gallery images | Gallery on the AliExpress tab. If Website Sale is installed, the same images are also copied to `product.image` |
| SKU image | Variant image |
| `offer_sale_price`, else `sku_price` | Vendor price, and the product cost when that currency is the company currency or has an exchange rate |
| `package` gross weight | Weight, in the system's weight unit (kg unless Odoo is set to pounds) |
| Package length, width, height | Centimetre fields on the product, plus volume in the system's volume unit |
| Product id and `https://www.aliexpress.com/item/{id}.html` | Fields on the product and on the AliExpress vendor line |
| `sku_id` | Variant field, internal reference when that is empty, and the vendor product code |
| SKU properties such as colour and size | Odoo attributes and variants. See below |
| `delivery_time` | Vendor lead time, when AliExpress sends it |

Nothing else from the response is stored. In particular the module does not keep `user_nick`, account email, user id, or any buyer or address field, and it does not call the order APIs.

Sale prices in this business are GST-inclusive. The import leaves the sales price at **0.00** unless **Set a sales price from a markup** is ticked. The formula is cost × (1 + markup%). **Add GST** is a separate tick, default off, at 10%. Tick it only when the marked-up figure is still ex-GST. The cost itself is the AliExpress price, with no GST added. An update does not clear a sales price you already set unless the markup tick is on. Linking an existing product does not change its name, description, images, category, or a sales price that is already filled in.

New products are storable and get no stock move and no on-hand quantity. AliExpress availability is shown on the preview only. The barcode is left empty unless **Assign next internal barcode** is ticked.

### Variants

Only the SKUs you tick are imported. One SKU is pre-ticked. Several SKUs start unticked.

If the ticked SKUs are a complete grid (every colour in every size, for example), they become real Odoo attributes. If they are not, Odoo would otherwise create the missing combinations, so they are imported as a single attribute named Variant, one value per SKU.

If this AliExpress product id or SKU is already on an Odoo product, the preview switches to **Update** or **Link** and **Create** is refused.

### Internal barcodes

The series is an EAN-13. The first 7 digits are `9354134`, the next 5 are the item reference, and the last digit is the GS1 check digit. Codes through `9354134032125` (item reference `03212`) are already in use. The next code is one item reference past the highest `9354134` barcode on any active or archived product or variant, and it is never `9354134000001` or a gap below that high-water mark. The check digit is calculated again for the new number. The series stops at item `99999`.

## AliExpress setup

1. Create a developer account at [openservice.aliexpress.com](https://openservice.aliexpress.com).
2. Register an application in a category that can call **AE-Dropshipper**. The console calls this out under Register an application, App Key and App Secret, and Request API permission.
3. Request permission for `aliexpress.ds.product.get` only. This module does not need order, logistics, or buyer permissions.
4. Set the OAuth callback URL to the value shown in Odoo after install: `https://<your-odoo-host>/mdg_aliexpress/oauth/callback`. For this business that is `https://erp.minidigital.com.au/mdg_aliexpress/oauth/callback` when `web.base.url` is that host. AliExpress must have the same URL.
5. If the console has an IP allow-list, add the Odoo server's outbound address.
6. In Odoo, as a Settings administrator, open **Settings → Inventory → AliExpress**. Save the App Key and App Secret. Either paste an access token from the console, or save first and click **Authorize**. **Refresh token** exchanges the refresh token. Test apps expire sooner than online apps. Refresh when the status says the token is close to expiry. The module also refreshes on its own when a stored expiry is inside 30 minutes and a refresh token is still valid.

The App Key, App Secret, and tokens are system parameters (`mdg_aliexpress_import.*`). They are not in this repository. Do not commit real credentials.

## Install

Dependencies, all Odoo 17 Community: `product`, `stock`, `purchase`.

```bash
# addons path must include the directory that contains mdg_aliexpress_import
odoo -d minidigital -i mdg_aliexpress_import --stop-after-init
```

Then, as an inventory administrator: **Inventory → Products → Import from AliExpress**. The same wizard is under **Purchase → Products**. Product variants need to be enabled if you want to see attribute values on the product form (Settings, or Inventory configuration). The records are created either way.

Open a product and use the **AliExpress** tab for the id, the listing URL, the package size in centimetres, and the gallery.

## Tests

Tests mock the HTTP call. They do not contact AliExpress.

```bash
odoo -d test --addons-path=<odoo>,<this-repo>/odoo-addons \
  -i mdg_aliexpress_import --test-enable --test-tags /mdg_aliexpress_import \
  --stop-after-init --without-demo=all
```

## Not included

Order placement, freight quotes, tracking, stock updates, and any write to a live database. Dropshipping a sale still has to be done outside this module.
