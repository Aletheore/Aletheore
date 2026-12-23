import { ApolloClient, gql } from "@apollo/client";
export async function f(client: ApolloClient<unknown>, sql: Builder) {
  await client.mutate({ mutation: gql`mutation Refund { refund(id: 1) }` });  // effect: call Refund
  sql.mutate({ mutation: "x" });  // not an effect
}
