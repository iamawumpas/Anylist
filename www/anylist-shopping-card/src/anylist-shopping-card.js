class AnylistShoppingCard extends HTMLElement {
  setConfig(config) {
    this.config = config;
  }

  getCardSize() {
    return 12;
  }

  connectedCallback() {
    this.render();
  }

  set hass(hass) {
    this._hass = hass;
    this.render();
  }

  render() {
    if (!this.isConnected) {
      return;
    }

    this.replaceChildren();
    const card = document.createElement("ha-card");
    card.header = "Anylist Shopping Card";

    const content = document.createElement("div");
    content.style.padding = "16px";
    content.textContent = "Initial card structure";
    card.append(content);
    this.append(card);
  }
}

customElements.define("anylist-shopping-card", AnylistShoppingCard);

window.customCards = window.customCards || [];
window.customCards.push({
  type: "anylist-shopping-card",
  name: "Anylist Shopping Card",
  description: "A mobile-friendly shopping list card for Anylist.",
});
