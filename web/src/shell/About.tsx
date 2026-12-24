import { Modal } from "@mantine/core";
import {
  IconBrandGithub,
  IconDatabase,
  IconDeviceMobile,
  IconExternalLink,
  IconMail,
  IconShieldLock,
  type Icon,
} from "@tabler/icons-react";
import delfi from "../assets/attributions/delfi.png";
import idsjmk from "../assets/attributions/idsjmk.svg";
import md from "../assets/attributions/md.svg";
import pid from "../assets/attributions/pid.svg";
import sz from "../assets/attributions/sz.svg";
import { Logo } from "../components/Logo";
import classes from "./About.module.css";

const REPOSITORY = "https://github.com/Sap1k/obehy";

/** The commit the app was built from (the web image's build passes it), empty in development. */
const COMMIT = import.meta.env.VITE_COMMIT ?? "";

const LINKS: { Icon: Icon; label: string; detail: string; href: string; external: boolean }[] = [
  {
    Icon: IconDeviceMobile,
    label: "Aplikace pro Android",
    detail: "Přidejte se k testování",
    href: "/testovani",
    external: false,
  },
  {
    Icon: IconBrandGithub,
    label: "Zdrojový kód",
    detail: "github.com/Sap1k/obehy",
    href: REPOSITORY,
    external: true,
  },
  {
    Icon: IconDatabase,
    label: "Otevřená data",
    detail: "GTFS a GTFS-RT k volnému použití",
    href: "https://motis.obehy.cz/get-feeds/",
    external: true,
  },
  {
    Icon: IconMail,
    label: "Kontakt",
    detail: "admin@obehy.cz",
    href: "mailto:admin@obehy.cz",
    external: false,
  },
  {
    Icon: IconShieldLock,
    label: "Ochrana soukromí",
    detail: "Co posíláme a co si pamatujeme",
    href: "/soukromi",
    external: false,
  },
];

/** Whose timetables (the static data; realtime has sources of its own) Oběhy is made from: each
 * logo in one colour, the text's, so it reads in either scheme; `height` evens out how large each
 * looks, `ratio` is its width to its height. */
const SOURCES: {
  heading: string;
  sources: { name: string; href: string; logo: string; height: number; ratio: number }[];
}[] = [
  {
    heading: "Celostátní jízdní řády",
    sources: [
      {
        name: "Ministerstvo dopravy",
        href: "https://md.gov.cz/",
        logo: md,
        height: 56,
        ratio: 1.744,
      },
      {
        name: "Správa železnic",
        href: "https://www.spravazeleznic.cz/",
        logo: sz,
        height: 40,
        ratio: 2.696,
      },
    ],
  },
  {
    heading: "Doplňující jízdní řády",
    sources: [
      { name: "PID", href: "https://pid.cz/", logo: pid, height: 24, ratio: 1.443 },
      { name: "IDS JMK", href: "https://www.idsjmk.cz/", logo: idsjmk, height: 20, ratio: 3.551 },
      { name: "DELFI", href: "https://www.delfi.de/", logo: delfi, height: 28, ratio: 2.321 },
    ],
  },
];

/** What Oběhy is, where its code and data are, and the version running. */
export function About({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  return (
    <Modal.Root
      opened={opened}
      onClose={onClose}
      centered
      size={440}
      radius="md"
      classNames={{ content: classes.content }}
    >
      <Modal.Overlay backgroundOpacity={0.35} blur={1} />
      <Modal.Content>
        <div className={`${classes.band} ob-dark-scope`}>
          <Logo height={40} className={classes.logo} />
          <Modal.CloseButton className={classes.close} aria-label="Zavřít" />
        </div>
        <div className={classes.body}>
          <Modal.Title className={classes.title}>O aplikaci</Modal.Title>
          <p className={classes.text}>
            Polohy vozidel, živé odjezdy a jízdní řády veřejné dopravy v celém Česku. Otevřený
            projekt, bez reklam.
          </p>
          <ul className={classes.links}>
            {LINKS.map(({ Icon, label, detail, href, external }) => (
              <li key={href}>
                <a
                  href={href}
                  className={classes.link}
                  {...(external ? { target: "_blank", rel: "noreferrer" } : {})}
                >
                  <span className={classes.icon} aria-hidden>
                    <Icon size={18} stroke={2} />
                  </span>
                  <span className={classes.linkText}>
                    <span className={classes.linkLabel}>{label}</span>
                    <span className={classes.linkDetail}>{detail}</span>
                  </span>
                  {external && (
                    <IconExternalLink
                      size={16}
                      stroke={2}
                      className={classes.external}
                      aria-label="(otevře jiný web)"
                    />
                  )}
                </a>
              </li>
            ))}
          </ul>
          <section aria-labelledby="about-sources" className={classes.sources}>
            <h3 id="about-sources" className={classes.heading}>
              Statická data
            </h3>
            {SOURCES.map(({ heading, sources }) => (
              <div key={heading}>
                <h4 className={classes.group}>{heading}</h4>
                <ul className={classes.logos}>
                  {sources.map(({ name, href, logo, height, ratio }) => (
                    <li key={name}>
                      <a
                        href={href}
                        target="_blank"
                        rel="noreferrer"
                        className={classes.source}
                        aria-label={`${name} (otevře jiný web)`}
                        title={name}
                      >
                        <span
                          className={classes.mark}
                          style={{
                            height,
                            width: Math.round(height * ratio),
                            maskImage: `url("${logo}")`,
                            WebkitMaskImage: `url("${logo}")`,
                          }}
                        />
                      </a>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
            <p className={classes.licence}>
              Jízdní řády spojujeme a upravujeme. Autobusová data jsou pod licencí{" "}
              <a
                href="https://creativecommons.org/licenses/by/4.0/deed.cs"
                target="_blank"
                rel="noreferrer"
              >
                CC BY 4.0
              </a>
              , vlaková pod{" "}
              <a
                href="https://creativecommons.org/publicdomain/zero/1.0/deed.cs"
                target="_blank"
                rel="noreferrer"
              >
                CC0
              </a>
              . Některé zastávky a trasy pocházejí z{" "}
              <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">
                OpenStreetMap
              </a>
              .
            </p>
          </section>
          <p className={classes.version}>
            Verze{" "}
            {COMMIT ? (
              <a
                href={`${REPOSITORY}/commit/${COMMIT}`}
                target="_blank"
                rel="noreferrer"
                className={classes.commit}
              >
                {COMMIT.slice(0, 7)}
              </a>
            ) : (
              "vývojová"
            )}
          </p>
        </div>
      </Modal.Content>
    </Modal.Root>
  );
}
