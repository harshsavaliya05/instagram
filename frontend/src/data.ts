/** Shared row shapes for API-backed pages. No mock data lives here. */

export type Target = {
  username: string;
  status: "active" | "private" | "not_found";
  posts: number;
  followers: string;
  following: string;
  bio: string;
  avatar: string | null;
  lastCheck: string;
  lastActivity: string;
  monitor: string;
};

export type Dummy = {
  name: string;
  status: "Live" | "Expiring" | "Banned" | "OTP needed" | "Unverified";
  lastCheck: string;
  targets: string[];
};
