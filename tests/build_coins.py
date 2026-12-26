"""Сценарий «новичок собирает игру с нуля»: только клики и ввод значений."""


def build(d):
    m = d.editor.model
    for name in ("Player", "Ground", "Coin", "Label"):
        d.enter("tool.type", name)
    d.enter("tool.var", "score=0")

    d.click("type.Player")
    d.click("insp.beh.platform")
    d.enter("insp.h", "48")
    d.place("Player", 100, 476)

    d.click("type.Ground")
    d.click("insp.beh.solid")
    d.enter("insp.w", "960")
    d.enter("insp.h", "40")
    d.cycle("insp.color", [150, 150, 160], lambda: m.data["types"]["Ground"]["color"])
    d.place("Ground", 480, 520)

    d.click("type.Coin")
    d.cycle("insp.color", [255, 205, 60], lambda: m.data["types"]["Coin"]["color"])
    d.cycle("insp.shape", "circle", lambda: m.data["types"]["Coin"]["shape"])
    d.enter("insp.w", "24")
    d.enter("insp.h", "24")
    for x, y in ((300, 484), (480, 400), (700, 484)):
        d.place("Coin", x, y)

    d.click("type.Label")
    d.cycle("insp.shape", "text", lambda: m.data["types"]["Label"]["shape"])
    d.enter("insp.w", "400")
    d.enter("insp.h", "36")
    d.place("Label", 240, 40)

    d.click("tool.rule")  # r1: сбор монет
    d.add("r1", "if", "overlaps")
    d.set("r1", "if", 0, 1, "Coin")
    d.add("r1", "do", "destroy")
    d.set("r1", "do", 0, 0, "Coin")
    d.add("r1", "do", "add_global")
    d.set("r1", "do", 1, 1, "1")
    d.add("r1", "do", "play_sound")
    d.set("r1", "do", 2, 0, "880")
    d.set("r1", "do", 2, 1, "80")

    d.click("tool.rule")  # r2: победа / счётчик
    d.add("r2", "if", "check")
    d.set("r2", "if", 0, 0, "count(Coin) == 0")
    d.add("r2", "do", "set_text")
    d.set("r2", "do", 0, 0, "Label")
    d.set("r2", "do", 0, 1, '"Победа! Очки: " + str(score)')
    d.add("r2", "do", "set_effect")
    d.set("r2", "do", 1, 1, "1")
    d.add("r2", "else", "set_text")
    d.set("r2", "else", 0, 0, "Label")
    d.set("r2", "else", 0, 1, '"Очки: " + str(score)')
    d.click("rule.r2.add_sub")  # r3: фанфара один раз
    d.add("r3", "if", "once")
    d.add("r3", "do", "play_sound")
    d.set("r3", "do", 0, 0, "1320")
    d.set("r3", "do", 0, 1, "300")
    d.click("tool.save")
