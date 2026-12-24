import { Button, Modal, useComputedColorScheme } from "@mantine/core";
import { IconCheck, IconExternalLink } from "@tabler/icons-react";
import journeyDark from "../../assets/app/cesta-dark.webp";
import journeyLight from "../../assets/app/cesta.webp";
import mapDark from "../../assets/app/mapa-dark.webp";
import mapLight from "../../assets/app/mapa.webp";
import { Logo } from "../../components/Logo";
import { usePersistentFlag } from "../../lib/storage";
import classes from "./TesterModal.module.css";

// Google Play lets in only members of the group, and counts only those who then opt in.
const STEPS = [
  {
    title: "Přidejte se do skupiny",
    detail: "Podle ní Google Play pozná, koho má k testu pustit.",
    action: "Otevřít skupinu",
    href: "https://groups.google.com/g/obehy-testeri",
  },
  {
    title: "Potvrďte účast v testu",
    detail: "Teprve tím se stanete testerem.",
    action: "Stát se testerem",
    href: "https://play.google.com/apps/testing/cz.obehy.app",
  },
  {
    title: "Nainstalujte si Oběhy",
    detail: "Z Obchodu Play, jako každou jinou aplikaci.",
    action: "Obchod Play",
    href: "https://play.google.com/store/apps/details?id=cz.obehy.app",
  },
] as const;

/** The invitation to test the Android app: what it looks like, and the steps to get it. A step
 * once opened is ticked, also after a reload, and the next one takes the emphasis. */
export function TesterModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const steps = [
    usePersistentFlag("obehy.testers.step1", "local"),
    usePersistentFlag("obehy.testers.step2", "local"),
    usePersistentFlag("obehy.testers.step3", "local"),
  ];
  const dark = useComputedColorScheme("light") === "dark";
  const next = steps.findIndex(([done]) => !done);
  return (
    <Modal.Root
      opened={opened}
      onClose={onClose}
      centered
      size={520}
      radius="md"
      classNames={{ content: classes.content }}
    >
      <Modal.Overlay backgroundOpacity={0.35} blur={1} />
      <Modal.Content>
        <div className={`${classes.band} ob-dark-scope`}>
          <div className={classes.intro}>
            <Logo height={36} className={classes.logo} />
            <Modal.Title className={classes.title}>Oběhy do kapsy</Modal.Title>
            <p className={classes.lead}>Vyzkoušejte novou aplikaci pro Android mezi prvními.</p>
          </div>
          <div className={classes.phones} aria-hidden>
            <img src={dark ? journeyDark : journeyLight} alt="" className={classes.back} />
            <img src={dark ? mapDark : mapLight} alt="" className={classes.front} />
          </div>
          <Modal.CloseButton className={classes.close} aria-label="Zavřít" />
        </div>
        <div className={classes.body}>
          <p className={classes.text}>
            Všechno udělejte se <strong>stejným účtem Google</strong>, jaký máte v Obchodě Play.
          </p>
          <ol className={classes.steps}>
            {STEPS.map(({ title, detail, action, href }, i) => {
              const [done, setDone] = steps[i]!;
              return (
                <li key={href} className={classes.step}>
                  <span className={classes.number} data-done={done || undefined} aria-hidden>
                    {done ? <IconCheck size={18} stroke={2.5} /> : i + 1}
                  </span>
                  <span className={classes.stepText}>
                    <span className={classes.stepTitle}>{title}</span>
                    <span className={classes.stepDetail}>{detail}</span>
                  </span>
                  <Button
                    component="a"
                    href={href}
                    target="_blank"
                    rel="noreferrer"
                    variant={i === next ? "filled" : "default"}
                    className={classes.action}
                    rightSection={<IconExternalLink size={16} stroke={2} aria-hidden />}
                    onClick={() => setDone(true)}
                  >
                    {action}
                  </Button>
                </li>
              );
            })}
          </ol>
          <p className={classes.note}>
            Tvrdí Google Play, že aplikace není dostupná? Zkuste to za hodinu znovu, nebo napište na{" "}
            <a href="mailto:admin@obehy.cz">admin@obehy.cz</a>.
          </p>
        </div>
      </Modal.Content>
    </Modal.Root>
  );
}
