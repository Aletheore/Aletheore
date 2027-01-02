use unleash_api_client::Client;
fn f(client: Client, bag: Bag) {
    if client.is_enabled("new-checkout") { go(); }  // effect: check new-checkout
    bag.is_enabled("x");  // not an effect
}
