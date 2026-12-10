import { useId, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { AREAS, LEVELS, type Area, type Level, type Permissions } from "../api/types";
import { useAuth } from "../app/context";
import { Access } from "../lib/access";
import { Banner, Empty, PageHead } from "./ui";

/*
 * Permission-aware pieces. Pages ask `useAuth().can(area, level)`; these components wrap the
 * common answers: a page the account cannot open, and a page it can only read.
 */

/** Shown instead of a page the account has no access to. */
export function NoAccess({ area }: { area?: Area }) {
  const { access } = useAuth();
  const anywhere = AREAS.some((a) => access.can(a, "view"));
  const label = area ? Access.areaInfo[area].label : "this dashboard";
  return (
    <>
      <PageHead title={area ? Access.areaInfo[area].label : "No access yet"} />
      <Empty
        action={
          <>
            {area && anywhere && <Link to="/">Go to a page you can use</Link>}
            <Link to="/account">Your account</Link>
          </>
        }
      >
        Your account ({Access.roleInfo[access.role].label.toLowerCase()}) has no access to {label}. Ask an owner if you need it.
      </Empty>
    </>
  );
}

/** Renders the page only when the account can at least view its area. */
export function RequireAccess({ area, children }: { area: Area; children: ReactNode }) {
  const { can } = useAuth();
  return can(area, "view") ? <>{children}</> : <NoAccess area={area} />;
}

/** One line at the top of a page the account can read but not change. */
export function ReadOnlyNote({ area }: { area: Area }) {
  return (
    <Banner tone="info">
      <strong>View only.</strong> Your account can see {Access.areaInfo[area].label.toLowerCase()} but not change it. Ask an owner if you need to make changes.
    </Banner>
  );
}

/**
 * Area by level grid. Without `onChange` it is read-only; `allowed` disables single cells
 * (for example levels above what the person editing has).
 */
export function AccessMatrix({
  value, onChange, allowed, caption,
}: {
  value: Permissions;
  onChange?: (area: Area, level: Level) => void;
  allowed?: (area: Area, level: Level) => boolean;
  caption: string;
}) {
  const name = useId();
  return (
    <div className="table-wrap">
      <table className="matrix">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Area</th>
            {LEVELS.map((level) => (
              <th scope="col" key={level}>
                {Access.levelInfo[level]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {AREAS.map((area) => {
            const info = Access.areaInfo[area];
            return (
              <tr key={area}>
                <th scope="row">
                  <div>{info.label}</div>
                  <div className="hint">{info.about}</div>
                </th>
                {LEVELS.map((level) => (
                  <td key={level}>
                    <input
                      type="radio"
                      name={`${name}-${area}`}
                      aria-label={`${info.label}: ${Access.levelInfo[level]}`}
                      checked={value[area] === level}
                      disabled={!onChange || (allowed ? !allowed(area, level) : false)}
                      onChange={() => onChange?.(area, level)}
                    />
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
