#property strict
#property description "Gold AI Trader read-only native economic calendar feed"

const string CalendarFile = "GoldAI-local.calendar";
const int CalendarCheckSeconds = 5;
const int CalendarFullRefreshSeconds = 60;

string Quote(const string inputText)
{
   string text = StringSubstr(inputText, 0, 180);
   StringReplace(text, "\\", "\\\\");
   StringReplace(text, "\"", "\\\"");
   StringReplace(text, "\r", " ");
   StringReplace(text, "\n", " ");
   StringReplace(text, "\t", " ");
   return "\"" + text + "\"";
}

string Metric(const double value, const bool available)
{
   return available && MathIsValidNumber(value) ? DoubleToString(value, 6) : "null";
}

string CalendarSnapshot(const datetime now)
{
   datetime server = TimeTradeServer();
   if(server <= 0 || !TerminalInfoInteger(TERMINAL_CONNECTED))
      return "";
   long shift = (long)MathRound((double)(server - now) / 900.0) * 900;
   datetime horizon = server + 48 * 3600;
   MqlCalendarValue values[];
   ResetLastError();
   int count = CalendarValueHistory(values, server - 12 * 3600, horizon);
   if(count < 0 || GetLastError() != 0)
      return "";
   string result = "[";
   int included = 0;
   for(int i = 0; i < count && !IsStopped(); ++i)
   {
      MqlCalendarEvent event;
      MqlCalendarCountry country;
      if(!CalendarEventById(values[i].event_id, event) ||
         (event.importance != CALENDAR_IMPORTANCE_HIGH && event.importance != CALENDAR_IMPORTANCE_MODERATE) ||
         !CalendarCountryById(event.country_id, country))
         continue;
      string currency = country.currency;
      if(StringFind("|USD|GBP|EUR|JPY|AUD|NZD|CAD|CHF|CNY|", "|" + currency + "|") < 0)
         continue;
      if(included > 0)
         result += ",";
      long stamp = (long)values[i].time - shift;
      result += StringFormat("{\"t\":%I64d,\"title\":%s,\"source\":\"MT5 Economic Calendar\","
                             "\"currency\":\"%s\",\"importance\":\"%s\",\"timed\":%s,"
                             "\"actual\":%s,\"forecast\":%s,\"previous\":%s}",
                             stamp, Quote(event.name), currency,
                             event.importance == CALENDAR_IMPORTANCE_HIGH ? "high" : "medium",
                             event.time_mode == CALENDAR_TIMEMODE_DATETIME ? "true" : "false",
                             Metric(values[i].GetActualValue(), stamp <= (long)now && values[i].HasActualValue()),
                             Metric(values[i].GetForecastValue(), values[i].HasForecastValue()),
                             Metric(values[i].GetPreviousValue(), values[i].HasPreviousValue()));
      included++;
      if(included > 160 || StringLen(result) > 25000)
         return "";
   }
   if(IsStopped())
      return "";
   return StringFormat("{\"source\":\"MT5 Economic Calendar\",\"observed_at\":%I64d,\"valid_until\":%I64d,"
                       "\"coverage_until\":%I64d,\"events\":%s]}",
                       (long)now, (long)now + 240, (long)horizon - shift, result);
}

bool PublishCalendar(const string json)
{
   uchar bytes[];
   int size = StringToCharArray(json, bytes, 0, WHOLE_ARRAY, CP_UTF8) - 1;
   if(size <= 0 || size > 32000)
      return false;
   int file = FileOpen("GoldAI-local.calendar.tmp", FILE_WRITE | FILE_BIN | FILE_COMMON);
   if(file == INVALID_HANDLE)
      return false;
   bool written = FileWriteArray(file, bytes, 0, size) == (uint)size;
   FileClose(file);
   return written && FileMove("GoldAI-local.calendar.tmp", FILE_COMMON, CalendarFile, FILE_COMMON | FILE_REWRITE);
}

void OnStart()
{
   if(MQLInfoInteger(MQL_TESTER))
      return;
   ulong changeId = 0;
   ulong nextCheck = 0;
   ulong nextFull = 0;
   while(!IsStopped())
   {
      ulong pulse = GetTickCount64();
      if(!TerminalInfoInteger(TERMINAL_CONNECTED) || AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
      {
         changeId = 0;
         nextCheck = 0;
         nextFull = 0;
      }
      else if(pulse >= nextCheck)
      {
         nextCheck = pulse + CalendarCheckSeconds * 1000;
         ulong priorId = changeId;
         MqlCalendarValue changes[];
         ResetLastError();
         int changed = CalendarValueLast(changeId, changes);
         if(changed >= 0 && GetLastError() == 0 && (changed > 0 || (priorId != 0 && changeId != priorId)))
            nextFull = 0;
         if(pulse >= nextFull)
         {
            string json = CalendarSnapshot(TimeGMT());
            bool published = json != "" && PublishCalendar(json);
            int interval = published ? CalendarFullRefreshSeconds : CalendarCheckSeconds;
            nextFull = GetTickCount64() + interval * 1000;
         }
      }
      Sleep(1000);
   }
}
