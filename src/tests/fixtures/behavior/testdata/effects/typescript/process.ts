import { spawn } from "node:child_process";
export function f(game: Game) {
  spawn("git", ["status"], { shell: true });  // effect: run git
  game.spawn("orc");  // not an effect
}
