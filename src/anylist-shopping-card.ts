interface HomeAssistant {
  states: Record<string, unknown>;
  callService(
    domain: string,
    service: string,
    data?: Record<string, unknown>,
  ): Promise<unknown>;
}

export interface AnylistShoppingCardConfig {
  type: "custom:anylist-shopping-card";
  entity?: string;
}

export {};
