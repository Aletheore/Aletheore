import boto3, os
s3 = boto3.client("s3")
def f(store):
    open("/data/a.txt", "w")  # effect: write /data/a.txt
    os.remove("/data/a.txt")  # effect: delete /data/a.txt
    s3.put_object(Bucket="media", Key="a", Body=b"")  # effect: write media
    store.open("a")  # not an effect
