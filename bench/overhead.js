// Limiter overhead benchmark: same stack, same load, with vs without the limiter.
//
//   baseline : GET /unlimited   (no Redis call)
//   limited  : GET /api/bench   (sliding window, limit high enough to admit all)
//
// Run inside the compose network so host networking doesn't dominate:
//   docker run --rm -i --network ratelimiter_default -e BASE_URL=http://nginx \
//     grafana/k6:0.54.0 run - < bench/overhead.js

import http from "k6/http";
import { check } from "k6";

const BASE = __ENV.BASE_URL || "http://localhost:8080";
const VUS = Number(__ENV.VUS || 50);
const DURATION = __ENV.DURATION || "30s";

export const options = {
  summaryTrendStats: ["avg", "med", "p(95)", "p(99)", "max"],
  scenarios: {
    baseline: { executor: "constant-vus", vus: VUS, duration: DURATION, exec: "baseline" },
    limited: {
      executor: "constant-vus", vus: VUS, duration: DURATION, exec: "limited",
      startTime: __ENV.LIMITED_START || "35s", // after baseline finishes + a short gap
    },
  },
  // Thresholds on tagged sub-metrics make k6 print per-scenario stats.
  thresholds: {
    "http_req_duration{scenario:baseline}": ["p(99)<10000"],
    "http_req_duration{scenario:limited}": ["p(99)<10000"],
    "http_reqs{scenario:baseline}": ["count>0"],
    "http_reqs{scenario:limited}": ["count>0"],
    checks: ["rate>0.99"],
  },
};

export function baseline() {
  const res = http.get(`${BASE}/unlimited`);
  check(res, { "200": (r) => r.status === 200 });
}

export function limited() {
  const res = http.get(`${BASE}/api/bench`);
  check(res, {
    "200": (r) => r.status === 200,
    "not degraded": (r) => r.headers["X-Ratelimit-Degraded"] === undefined,
  });
}
