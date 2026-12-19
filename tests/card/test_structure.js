"use strict";

if (!require("node:fs").existsSync("www/anylist-shopping-card/anylist-shopping-card.js")) {
  throw new Error("The Lovelace card entry point is missing");
}
