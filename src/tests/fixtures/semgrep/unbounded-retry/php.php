<?php
while ($retry) { // ruleid: unbounded-retry-loop
    $client->request();
}
while ($retry && $attempts < MAX_RETRIES) { // ruleid: retry-loop-missing-backoff
    $client->request();
}
// ok: unbounded-retry-loop
for ($attempt = 0; $attempt < 3; $attempt++) { // ruleid: retry-loop-missing-backoff
    $client->request();
}
for ($retryAttempt = 0; $retryAttempt < 3; $retryAttempt++) {
    usleep(100000);
    $client->request();
} // ok: retry-loop-missing-backoff
