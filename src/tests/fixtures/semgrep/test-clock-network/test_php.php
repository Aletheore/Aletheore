<?php
function test_clock() {
    usleep(1000); // ruleid: test-network-or-clock-dependency
    fakeClock->sleep(1000);
}
