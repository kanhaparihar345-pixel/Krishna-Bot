import { MongoClient, type Db } from 'mongodb';

const DATABASE_NAME = 'krishna_otp_bot';
let client: MongoClient | undefined;
let connection: Promise<MongoClient> | undefined;

async function connectedClient(): Promise<MongoClient> {
  const uri = process.env.MONGODB_URI?.trim();
  if (!uri) throw new Error('MongoDB integration is not configured');
  if (!connection) {
    client = new MongoClient(uri, {
      // Claim rush mein 8 connections kam padte the — pool bada rakha
      // hai taaki requests queue na hon. minPoolSize warm connections
      // rakhta hai taaki pehla claim bhi cold-connect ka wait na kare.
      maxPoolSize: 32,
      minPoolSize: 2,
      maxIdleTimeMS: 120_000,
      serverSelectionTimeoutMS: 5_000,
      socketTimeoutMS: 15_000,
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
