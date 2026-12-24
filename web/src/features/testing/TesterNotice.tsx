import { CloseButton, UnstyledButton } from "@mantine/core";
import { IconDeviceMobile } from "@tabler/icons-react";
import classes from "./TesterNotice.module.css";

/** The way back to the invitation (TesterModal): a card in the navbar, on the phone a strip under
 * the top bar. */
export function TesterNotice({ onOpen, onDismiss }: { onOpen: () => void; onDismiss: () => void }) {
  return (
    <aside className={classes.root} aria-label="Testování aplikace">
      <UnstyledButton className={classes.open} onClick={onOpen}>
        <IconDeviceMobile size={20} stroke={2} className={classes.icon} aria-hidden />
        Chcete testovat aplikaci pro Android?
      </UnstyledButton>
      <CloseButton size="md" className={classes.close} onClick={onDismiss} aria-label="Skrýt" />
    </aside>
  );
}
