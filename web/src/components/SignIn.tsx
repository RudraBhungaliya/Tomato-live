import { type FormEvent, useState } from "react";
import { message, post } from "../api";
import type { Actor } from "../types";
import { TomatoPlanet } from "./Cosmos";
import { Button, Notice } from "./ui";

const FIELD =
  "w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2.5 text-zinc-100 placeholder:text-zinc-400";

export function SignIn({ onSignIn }: { onSignIn: (user: Actor) => void }) {
  const [joining, setJoining] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const account = { email: form.get("email"), password: form.get("password") };
    setBusy(true);
    setError("");
    try {
      const { access_token, user } = await post<{
        access_token: string;
        user: Omit<Actor, "token">;
      }>(
        joining ? "/api/auth/register" : "/api/auth/login",
        undefined,
        joining ? { ...account, name: form.get("name"), role: form.get("role") } : account,
      );
      onSignIn({ id: user.id, name: user.name, role: user.role, token: access_token });
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  };

  return (
    <div className="grid h-full place-content-center justify-items-center gap-6 overflow-y-auto p-4">
      <TomatoPlanet className="w-60" />
      <form onSubmit={submit} className="card w-[min(24rem,calc(100vw-2rem))] space-y-4 p-6">
        <h1 className="flex items-center gap-2 font-display text-base font-medium text-white">
          <img src="/favicon.svg" alt="" className="size-6" />
          {joining ? "Create your account" : "Sign in to Tomato Live"}
        </h1>
        {joining && (
          <>
            <fieldset className="grid grid-cols-2 gap-2">
              <legend className="mb-1 text-zinc-400">I want to</legend>
              {[
                ["CUSTOMER", "Order food"],
                ["RIDER", "Deliver food"],
              ].map(([role, label], n) => (
                <label
                  key={role}
                  className="flex cursor-pointer items-center gap-2 rounded-lg border border-white/10 px-3 py-2.5 has-checked:border-tomato has-checked:bg-tomato/10"
                >
                  <input type="radio" name="role" value={role} defaultChecked={n === 0} className="accent-tomato" />
                  {label}
                </label>
              ))}
            </fieldset>
            <label className="block space-y-1">
              <span className="text-zinc-400">Your name</span>
              <input name="name" autoComplete="name" required maxLength={200} className={FIELD} />
            </label>
          </>
        )}
        <label className="block space-y-1">
          <span className="text-zinc-400">Email</span>
          <input name="email" type="email" autoComplete="username" required className={FIELD} />
        </label>
        <label className="block space-y-1">
          <span className="text-zinc-400">Password{joining && ", at least 8 characters"}</span>
          <input
            name="password"
            type="password"
            autoComplete={joining ? "new-password" : "current-password"}
            minLength={joining ? 8 : undefined}
            required
            className={FIELD}
          />
        </label>
        {error && <Notice tone="tomato">{error}</Notice>}
        <Button primary type="submit" disabled={busy} className="w-full py-2.5">
          {busy ? "One moment" : joining ? "Create account" : "Sign in"}
        </Button>
        <p className="text-center text-zinc-400">
          {joining ? "Already have an account?" : "New here?"}{" "}
          <button
            type="button"
            className="text-zinc-100 underline underline-offset-2"
            onClick={() => {
              setJoining(!joining);
              setError("");
            }}
          >
            {joining ? "Sign in" : "Create an account"}
          </button>
        </p>
      </form>
    </div>
  );
}
