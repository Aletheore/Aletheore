import { promises as fs } from "fs";
import { S3Client, PutObjectCommand } from "@aws-sdk/client-s3";
const s3 = new S3Client({});
export async function f(store: Store) {
  await fs.writeFile("/data/a.txt", "x");  // effect: write /data/a.txt
  await s3.send(new PutObjectCommand({ Bucket: "media", Key: "a" }));  // effect: write media
  store.writeFile("a");  // not an effect
}
