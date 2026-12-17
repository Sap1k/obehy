import { breakable } from "./stops";

describe("breakable", () => {
  it("lets a name wrap after each comma it writes without a space", () => {
    expect(breakable("Praha,Hlavní nádraží")).toBe("Praha,\u200BHlavní nádraží");
    expect(breakable("Nový Bor,,nám.")).toBe("Nový Bor,,\u200Bnám.");
  });

  it("leaves names without such a comma as they are", () => {
    expect(breakable("Praha, Florenc")).toBe("Praha, Florenc");
    expect(breakable("Mimoň")).toBe("Mimoň");
  });
});
