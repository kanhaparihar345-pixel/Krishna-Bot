import { MongoClient, type Db } from 'mongodb';

const DATABASE_NAME = 'krishna_otp_bot';
let client: MongoClient | undefined;
let connection: Promise<MongoClient> | undefined;

async function connectedClient(): Promise<MongoClient> {
  const uri = process.env.MONGODB_URI?.trim();
  if (!uri) throw new Error('MongoDB integration is not configured');
  if (!connection) {
    client = new MongoClient(uri, {
      // Keep a larger warm pool for concurrent gift claims, but bound the
      // wait queue so overloaded requests fail visibly and can be retried.
      maxPoolSize: 64,
      minPoolSize: 4,
      maxIdleTimeMS: 120_000,
      serverSelectionTimeoutMS: 5_000,
      waitQueueTimeoutMS: 12_000,
      socketTimeoutMS: 30_000,
      appName: 'krishna-otp-panel',
    });
    connection = client.connect().catch(async (error: unknown) => {
      const failedClient = client;
      client = undefined;
      connection = undefined;
      await failedClient?.close().catch(() => undefined);
      throw error;
    });
  }
  return connection;
}

export async function getBotDatabase(): Promise<Db> {
  return (await connectedClient()).db(DATABASE_NAME);
}

export async function closeDatabase(): Promise<void> {
  const current = client;
  client = undefined;
  connection = undefined;
  if (current) await current.close();
}
