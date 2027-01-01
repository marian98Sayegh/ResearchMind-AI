import { createContext, useContext } from "react";

/** What this visitor may do. `readOnly`: an anonymous demo visitor, who can change nothing. `research`: false on the hosted demo, where the server
 *  refuses to start any run (the interface says so instead of offering a button that can only fail). Defaults are the unrestricted local behaviour. */
export interface Caps { readOnly: boolean; research: boolean }
export const CapsContext = createContext<Caps>({ readOnly: false, research: true });
export const useCaps = () => useContext(CapsContext);
