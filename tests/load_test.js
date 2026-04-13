import http from 'k6/http';
import { check, sleep } from 'k6';

export const options = {
  stages: [
    { duration: '30s', target: 50 },   // ramp up
    { duration: '1m',  target: 200 },  // sustained load
    { duration: '30s', target: 0 },    // ramp down
  ],
  thresholds: {
    http_req_duration: ['p(95)<500'], // 95% of requests must complete below 500ms
  },
};

const BASE_URL = __ENV.API_URL || 'http://localhost:80';

export default function () {
  const userId = Math.floor(Math.random() * 10000);
  
  // Mix of reads and writes (80% read, 20% write)
  if (Math.random() < 0.8) {
    const res = http.get(`${BASE_URL}/api/users/${userId}`);
    check(res, {
      'get status is 200 or 404': (r) => r.status === 200 || r.status === 404,
    });
  } else {
    const payload = JSON.stringify({
      id: userId,
      username: `user_${userId}`,
      email: `user_${userId}@example.com`,
    });
    
    const params = {
      headers: {
        'Content-Type': 'application/json',
      },
    };
    
    const res = http.post(`${BASE_URL}/api/users`, payload, params);
    check(res, {
      'post status is 201 or 409': (r) => r.status === 201 || r.status === 409,
    });
  }
  
  sleep(0.1);
}
